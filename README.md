# CoopFinNetwork SDK for Python

Python 3.8+, standard library only.

```
pip install coopfinnetwork
```

```python
import os
from coopfinnetwork import CoopFinNetwork

cfn = CoopFinNetwork(
    api_key=os.environ["CFN_API_KEY"],
    secret_key=os.environ["CFN_SECRET_KEY"],
    environment="sandbox",  # default. Use "live" for real payments.
)

# Hosted checkout: send your customer to checkout_url
s = cfn.checkout.create_session(
    order_id="order-1043",
    amount="25.00",  # USD
    description="Order #1043",
    success_url="https://shop.example.com/paid",
    error_url="https://shop.example.com/failed",
)
print(s["checkout_url"])

# Later: is it paid?
if cfn.checkout.get_session("order-1043")["paid"]:
    ...  # fulfil the order
```

## Card payments

Visa and Mastercard from your customers: they go straight to the card page. Live needs the Card payments service
and a payout account; in the sandbox you simulate success or failure. Minimum 5 USD.

```python
p = cfn.card_payments.create(reference_id="order-1044", amount="25.00", description="Order #1044",
                             success_url="https://shop.example.com/paid", error_url="https://shop.example.com/failed")
# send the customer to p["payment_url"], then:
s = cfn.card_payments.get("order-1044")  # s["paid"]
cfn.checkout.cancel_subscription("plan-7")  # subscriptions: create with interval="month" and email
```

## Sandbox and live

Sandbox and live use separate keys. In `sandbox` nothing is charged: the checkout page shows a
"test mode" banner and lets you simulate a successful or a failed payment. A live key is refused
by the sandbox environment and the other way round. Live needs a verified account.

## Cards

```python
holder = cfn.cardholders.create(firstname="Ada", lastname="Lovelace", email="ada@example.com",
                                gender="F", country="HT", id_type="PASSPORT", id_number="AB123456",
                                front_id_image="https://...", face_id_image="https://...")
card = cfn.cards.create("visa", cardholder_id=holder["cardholder_id"], reference="card-1")  # or "mastercard"
cfn.cards.fund("visa", card_id=card["card_id"], amount=25, reference="fund-1")
cfn.cards.get("visa", card["card_id"])              # balance, status; full=True adds number and CVV
cfn.cards.transactions("visa", card["card_id"])
```

Cardholders, Visa virtual cards and Mastercard virtual card creation also work in `sandbox`.

## Other services

```python
cfn.wallet.balance()
cfn.esim.plans(country="France")
order = cfn.esim.order(bundle_id=1, refill_mb=1024, refill_days=30,
                       reference="my-unique-ref", customer_email="customer@example.com")["order"]
png = cfn.esim.qr(order["ref"])  # PNG bytes once the eSIM is ready
cfn.airtime.operators("CO", phone="573001234567")
cfn.airtime.send(country="CO", phone="573001234567", operator_id=88, amount_usd=10, reference="topup-1")
cfn.request("GET", "/wallet/get_balance")  # any other endpoint
```

Parameters keep the API's own names (snake_case): see https://coopfinnetwork.com/developers.
Orders and top-ups take a `reference`: replaying it never charges twice.

## Errors

Every failure raises `CoopFinNetworkError` (`.status`, `.message`, `.body`); refused keys raise
`AuthenticationError`. `status` is 0 for network errors and timeouts. Tokens are fetched and
renewed for you.

## Tests

```
python -m unittest discover -s tests
CFN_TEST_BASE=... CFN_TEST_KEY=... CFN_TEST_SECRET=... python -m unittest discover -s tests   # + integration
```
