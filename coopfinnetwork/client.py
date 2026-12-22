import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = "https://api.coopfinnetwork.com"


class CoopFinNetworkError(Exception):
    """Any failed call: an API error (status >= 400 or {"status": "error"}), a network error or a timeout."""

    def __init__(self, message, status=0, body=None):
        super().__init__(message)
        self.message = message
        self.status = status  # HTTP status (0 = network error or timeout)
        self.body = body      # decoded response, when there is one


class AuthenticationError(CoopFinNetworkError):
    """The API key or secret key was refused, or the token could not be renewed."""


def _decode(raw):
    """The API may print PHP warnings before the JSON: decode from the first brace."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
    i = text.find("{")
    if i < 0:
        return None
    try:
        data = json.loads(text[i:])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _message(data, status):
    if data:
        if isinstance(data.get("message"), str) and data["message"]:
            return data["message"]
        if isinstance(data.get("messages"), list) and data["messages"]:
            return " ".join(str(m) for m in data["messages"])
    return "Request failed (HTTP %d)." % status


class CoopFinNetwork:
    """Client. `environment` defaults to "sandbox" (no real money); use "live" for real payments.

    `transport` (tests): callable(method, url, headers, body_bytes_or_None, timeout) -> (status, bytes, content_type).
    """

    def __init__(self, api_key, secret_key, environment="sandbox", base_url=DEFAULT_BASE_URL, timeout=30, transport=None):
        if not api_key or not secret_key:
            raise ValueError("api_key and secret_key are required.")
        if environment not in ("sandbox", "live"):
            raise ValueError("environment must be 'sandbox' or 'live'.")
        self.environment = environment
        self._key = api_key
        self._secret = secret_key
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport or self._urllib
        self._token = None
        self._token_expires = 0.0
        self.checkout = _Checkout(self)
        self.card_payments = _CardPayments(self)
        self.esim = _Esim(self)
        self.airtime = _Airtime(self)
        self.wallet = _Wallet(self)
        self.cardholders = _Cardholders(self)
        self.cards = _Cards(self)

    # -- transport ---------------------------------------------------------------------------------------------
    @staticmethod
    def _urllib(method, url, headers, body, timeout):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:  # 4xx / 5xx still carry the API's JSON error
            return e.code, e.read(), e.headers.get("Content-Type", "") if e.headers else ""
        except (socket.timeout, TimeoutError):
            raise CoopFinNetworkError("The request timed out.")
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise CoopFinNetworkError("The request timed out.")
            raise CoopFinNetworkError("Network error: %s" % e.reason)

    # -- authentication ----------------------------------------------------------------------------------------
    def _authenticate(self, force=False):
        if not force and self._token and time.time() < self._token_expires:
            return self._token
        status, raw, _ = self._transport(
            "POST", "%s/v1/%s/token" % (self._base, self.environment),
            {"Content-Type": "application/json", "Accept": "application/json"},
            json.dumps({"api_key": self._key, "secret_key": self._secret}).encode(), self._timeout)
        data = _decode(raw)
        if not data or not isinstance(data.get("token"), str) or not data["token"]:
            raise AuthenticationError(
                (data or {}).get("message") or "Authentication failed: check your API key and secret key, and that they belong to the %s environment." % self.environment,
                status, data)
        self._token = data["token"]
        self._token_expires = time.time() + max(60, int(data.get("expires_in") or 86400) - 300)
        return self._token

    # -- requests ----------------------------------------------------------------------------------------------
    def request(self, method, path, query=None, body=None, timeout=None, binary=False):
        """Calls any endpoint. `path` is relative to /v1/{environment}, e.g. "/wallet/get_balance".

        Returns the decoded JSON (dict), or PNG bytes when `binary` is true and the API answers with an image.
        """
        url = "%s/v1/%s%s" % (self._base, self.environment, path)
        if query:
            q = {k: v for k, v in query.items() if v is not None and v != ""}
            if q:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q)
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(2):
            token = self._authenticate(force=attempt == 1)
            status, raw, ctype = self._transport(
                method.upper(), url,
                {"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json"},
                data, timeout or self._timeout)
            if status != 401:  # an expired token: renew it once and retry
                break
        if binary and 200 <= status < 300 and (ctype or "").lower().startswith("image/"):
            return bytes(raw)
        decoded = _decode(raw)
        if status < 200 or status >= 300 or decoded is None or decoded.get("status") == "error":
            cls = AuthenticationError if status == 401 else CoopFinNetworkError
            raise cls(_message(decoded, status), status, decoded)
        return decoded


class _Resource:
    def __init__(self, client):
        self._c = client


class _Checkout(_Resource):
    def create_session(self, **params):
        """Creates a hosted checkout session: send your customer to the returned checkout_url.
        The same order_id with the same amount returns the same session."""
        return self._c.request("POST", "/payment/checkout/create_session", body=params)

    def get_session(self, order_id):
        """Reads a session and its payments by your order_id. `paid` is True once a payment succeeded."""
        return self._c.request("GET", "/payment/checkout/get_session", query={"order_id": order_id})

    def cancel_subscription(self, order_id, at_period_end=True):
        """Cancels the subscription of an order (live only). By default it runs until the end of the paid period; pass False to stop now (no refund)."""
        return self._c.request("POST", "/payment/checkout/cancel_subscription", body={"order_id": order_id, "at_period_end": at_period_end})


class _CardPayments(_Resource):
    """Visa and Mastercard payments from your customers (not the cards you issue). Live needs the Card payments service."""

    def create(self, **params):
        """Card payment: send your customer to the returned payment_url (card page only). Amount in USD, your own unique reference_id. Add interval "month" or "year" (with email, live only) for a subscription."""
        return self._c.request("POST", "/payment/card/create_payment", body=params)

    def get(self, reference_id):
        """Reads a card payment by your reference_id: payment_status is pending, success or failed; paid is true once it succeeded."""
        return self._c.request("GET", "/payment/card/get_payment", query={"reference_id": reference_id})


class _Esim(_Resource):
    def plans(self, country=None):
        """Without `country`: the covered countries. With it: the plans that cover it, with prices."""
        return self._c.request("GET", "/esim/plans", query={"country": country})

    def order(self, **params):
        """Orders an eSIM. Pass a unique `reference` (idempotency): replaying it never orders twice.
        Optional `customer_email` receives the install code by email once the eSIM is ready."""
        return self._c.request("POST", "/esim/order", body=params, timeout=90)

    def status(self, ref=None):
        """One order (by ref) with its install code and remaining data, or your latest orders without a ref."""
        return self._c.request("GET", "/esim/status", query={"ref": ref})

    def qr(self, ref):
        """The install QR code of a ready eSIM, as PNG bytes."""
        return self._c.request("GET", "/esim/qr", query={"ref": ref}, binary=True)


class _Airtime(_Resource):
    def operators(self, country, phone=None):
        return self._c.request("GET", "/airtime/operators", query={"country": country, "phone": phone})

    def send(self, **params):
        """Sends a top-up. Pass a unique `reference` (idempotency)."""
        return self._c.request("POST", "/airtime/send", body=params, timeout=90)

    def status(self, ref=None):
        return self._c.request("GET", "/airtime/status", query={"ref": ref})


class _Wallet(_Resource):
    def balance(self):
        return self._c.request("GET", "/wallet/get_balance")


def _brand(brand):
    b = str(brand or "").lower()
    if b not in ("visa", "mastercard"):
        raise ValueError("brand must be 'visa' or 'mastercard'.")
    return b


class _Cardholders(_Resource):
    def create(self, **params):
        """Registers a cardholder (KYC data and image URLs). Required before issuing a card."""
        return self._c.request("POST", "/cardholder/create_cardholder", body=params)

    def get(self, cardholder_id):
        return self._c.request("GET", "/cardholder/get_cardholder", query={"cardholder_id": cardholder_id})


class _Cards(_Resource):
    """Virtual cards. The first argument is the brand: "visa" or "mastercard"."""

    def create(self, brand, **params):
        """Issues a virtual card: cardholder_id, reference (optional). Visa returns the card details once, here only."""
        return self._c.request("POST", "/%s/create_virtualcard" % _brand(brand), body=params)

    def get(self, brand, card_id, full=False):
        """Card details and balance. `full=True` adds the number and CVV (read at the issuer, never stored by us)."""
        return self._c.request("GET", "/%s/get_virtualcard" % _brand(brand), query={"card_id": card_id, "full": 1 if full else None})

    def fund(self, brand, **params):
        """Funds a card from your wallet: card_id, amount, reference (optional).
        A Visa top-up may answer "pending" (webhooks card.fund.completed / card.fund.failed)."""
        b = _brand(brand)
        return self._c.request("POST", "/%s/%s" % (b, "fund_card" if b == "visa" else "fund_virtualcard"), body=params)

    def fund_status(self, request_id=None, reference=None):
        """Status of a Visa top-up, by request_id or reference."""
        return self._c.request("GET", "/visa/get_fund", query={"request_id": request_id, "reference": reference})

    def transactions(self, brand, card_id, page=None):
        return self._c.request("GET", "/%s/get_virtualcard_transactions" % _brand(brand), query={"card_id": card_id, "page": page})

    def limits(self, card_id=None):
        """Mastercard company limits (and the card's usage when card_id is given)."""
        return self._c.request("GET", "/mastercard/get_limits", query={"card_id": card_id})
