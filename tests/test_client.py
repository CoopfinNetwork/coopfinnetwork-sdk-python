import json
import os
import sys
import unittest
import urllib.request
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from coopfinnetwork import AuthenticationError, CoopFinNetwork, CoopFinNetworkError  # noqa: E402


def reply(status, body, ctype="application/json"):
    raw = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
    return status, raw, ctype


def client(handler, **kw):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": headers, "body": json.loads(body) if body else None, "timeout": timeout})
        return handler(url, len(calls))

    kw.setdefault("base_url", "https://api.test")
    return CoopFinNetwork("k", "s", transport=transport, **kw), calls


class UnitTests(unittest.TestCase):
    def test_defaults_and_validation(self):
        c, _ = client(lambda u, n: reply(200, {}))
        self.assertEqual(c.environment, "sandbox")
        with self.assertRaises(ValueError):
            CoopFinNetwork("k", "")
        with self.assertRaises(ValueError):
            CoopFinNetwork("k", "s", environment="prod")

    def test_card_payments_and_subscription_cancel(self):
        c, calls = client(lambda u, n: reply(200, {"token": "T"} if u.endswith("/token") else {"status": "success"}))
        c.card_payments.create(reference_id="r1", amount="25.00")
        c.card_payments.get("r 1")
        c.checkout.cancel_subscription("o1")
        self.assertEqual(calls[1]["url"], "https://api.test/v1/sandbox/payment/card/create_payment")
        self.assertEqual(calls[1]["body"]["reference_id"], "r1")
        self.assertEqual(calls[2]["url"], "https://api.test/v1/sandbox/payment/card/get_payment?reference_id=r+1")
        self.assertEqual(calls[3]["body"], {"order_id": "o1", "at_period_end": True})

    def test_authenticates_once_and_reuses_the_token(self):
        c, calls = client(lambda u, n: reply(200, {"token": "T1", "expires_in": 86400}) if u.endswith("/token") else reply(200, {"status": "success", "balance": 5}), environment="live")
        c.wallet.balance()
        c.wallet.balance()
        self.assertEqual(len([x for x in calls if x["url"] == "https://api.test/v1/live/token"]), 1)
        self.assertEqual(calls[0]["body"], {"api_key": "k", "secret_key": "s"})
        self.assertEqual(calls[1]["headers"]["Authorization"], "Bearer T1")
        self.assertEqual(calls[1]["url"], "https://api.test/v1/live/wallet/get_balance")

    def test_bad_keys_even_with_http_200(self):
        c, _ = client(lambda u, n: reply(200, {"status": "error", "message": "Invalid secret_key or public_key."}))
        with self.assertRaises(AuthenticationError) as cm:
            c.wallet.balance()
        self.assertIn("Invalid secret_key", str(cm.exception))

    def test_renews_an_expired_token_once(self):
        state = {"n": 0}

        def handler(u, n):
            if u.endswith("/token"):
                state["n"] += 1
                return reply(200, {"token": "T%d" % state["n"]})
            return reply(401, {"status": "error", "message": "The token has expired"}) if state["n"] < 2 else reply(200, {"status": "success", "ok": True})

        c, _ = client(handler)
        self.assertTrue(c.wallet.balance()["ok"])
        self.assertEqual(state["n"], 2)

    def test_checkout_uses_api_field_names(self):
        def handler(u, n):
            if u.endswith("/token"):
                return reply(200, {"token": "T"})
            return reply(200, {"status": "success", "session": "abc"}) if "create_session" in u else reply(200, {"status": "success", "paid": True})

        c, calls = client(handler)
        s = c.checkout.create_session(order_id="o1", amount="25.00", description="d", success_url="https://a/s", error_url="https://a/e")
        self.assertEqual(s["session"], "abc")
        self.assertEqual(calls[1]["body"]["order_id"], "o1")
        self.assertTrue(c.checkout.get_session("o 1")["paid"])
        self.assertEqual(calls[2]["url"], "https://api.test/v1/sandbox/payment/checkout/get_session?order_id=o+1")

    def test_api_error_carries_status_message_body(self):
        c, _ = client(lambda u, n: reply(200, {"token": "T"}) if u.endswith("/token") else reply(400, {"status": "error", "messages": ["Invalid email address.", "amount is required"]}))
        with self.assertRaises(CoopFinNetworkError) as cm:
            c.checkout.create_session()
        e = cm.exception
        self.assertNotIsInstance(e, AuthenticationError)
        self.assertEqual((e.status, e.message, e.body["status"]), (400, "Invalid email address. amount is required", "error"))

    def test_tolerates_php_warnings_before_json(self):
        c, _ = client(lambda u, n: reply(200, {"token": "T"}) if u.endswith("/token") else reply(200, '<br />\nWarning: x\n{"status":"success","balance":1}'))
        self.assertEqual(c.wallet.balance()["balance"], 1)

    def test_qr_returns_png_and_not_ready_raises(self):
        state = {"ready": False}
        png = b"\x89PNG\r\n"

        def handler(u, n):
            if u.endswith("/token"):
                return reply(200, {"token": "T"})
            return reply(200, png, "image/png") if state["ready"] else reply(409, {"status": "error", "message": "The eSIM is not ready yet."})

        c, _ = client(handler)
        with self.assertRaises(CoopFinNetworkError) as cm:
            c.esim.qr("ESM1")
        self.assertEqual(cm.exception.status, 409)
        state["ready"] = True
        self.assertEqual(c.esim.qr("ESM1"), png)

    def test_cards_brand_routing_and_field_names(self):
        c, calls = client(lambda u, n: reply(200, {"token": "T"}) if u.endswith("/token") else reply(200, {"status": "success"}), environment="live")
        c.cardholders.get("ch_1")
        c.cards.create("Visa", cardholder_id="ch_1", reference="r1")
        c.cards.get("mastercard", "vc_1", full=True)
        c.cards.fund("visa", card_id="vc_1", amount=25)
        c.cards.fund("mastercard", card_id="vc_2", amount=10)
        c.cards.transactions("mastercard", "vc_2", 2)
        c.cards.fund_status(reference="r9")
        c.cards.limits()
        seen = [x["method"] + " " + x["url"].replace("https://api.test/v1/live", "") for x in calls if not x["url"].endswith("/token")]
        self.assertEqual(seen, [
            "GET /cardholder/get_cardholder?cardholder_id=ch_1",
            "POST /visa/create_virtualcard",
            "GET /mastercard/get_virtualcard?card_id=vc_1&full=1",
            "POST /visa/fund_card",
            "POST /mastercard/fund_virtualcard",
            "GET /mastercard/get_virtualcard_transactions?card_id=vc_2&page=2",
            "GET /visa/get_fund?reference=r9",
            "GET /mastercard/get_limits",
        ])
        with self.assertRaises(ValueError):
            c.cards.create("amex")

    def test_network_error(self):
        def handler(u, n):
            raise CoopFinNetworkError("Network error: refused")

        c, _ = client(handler)
        with self.assertRaises(CoopFinNetworkError) as cm:
            c.wallet.balance()
        self.assertEqual(cm.exception.status, 0)


BASE = os.environ.get("CFN_TEST_BASE")


@unittest.skipUnless(BASE, "set CFN_TEST_BASE (and CFN_TEST_KEY / CFN_TEST_SECRET) to run")
class IntegrationTests(unittest.TestCase):
    def post(self, path, payload):
        req = urllib.request.Request(BASE + "/v1/live/payment/checkout/" + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_sandbox_checkout_end_to_end(self):
        import time
        cfn = CoopFinNetwork(os.environ["CFN_TEST_KEY"], os.environ["CFN_TEST_SECRET"], base_url=BASE)
        order_id = "sdk-py-%d" % int(time.time())
        p = dict(order_id=order_id, amount="25.00", description="SDK test", success_url="https://shop.example.com/paid", error_url="https://shop.example.com/failed")
        s = cfn.checkout.create_session(**p)
        self.assertIn("pay?session=", s["checkout_url"])
        self.assertEqual(cfn.checkout.create_session(**p)["session"], s["session"])
        g = cfn.checkout.get_session(order_id)
        self.assertFalse(g["paid"])
        self.assertTrue(g["sandbox"])
        sel = self.post("select_method.php", {"session": s["session"], "method": "moncash"})
        tx = parse_qs(urlparse(sel["redirect_url"]).query)["tx"][0]
        self.post("test_pay.php", {"session": s["session"], "tx": tx, "result": "success"})
        g = cfn.checkout.get_session(order_id)
        self.assertTrue(g["paid"])
        self.assertEqual(g["payments"][0]["payment_status"], "success")
        with self.assertRaises(CoopFinNetworkError) as cm:
            cfn.checkout.create_session(**dict(p, amount="30.00"))
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(CoopFinNetworkError) as cm:
            cfn.checkout.create_session(**dict(p, order_id="bad", success_url="http://insecure.example.com"))
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("success_url", cm.exception.message)

    def test_bad_keys(self):
        with self.assertRaises(AuthenticationError):
            CoopFinNetwork("nope", "nope", base_url=BASE).checkout.get_session("x")


if __name__ == "__main__":
    unittest.main()
