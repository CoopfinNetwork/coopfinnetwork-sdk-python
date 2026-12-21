"""CoopFinNetwork SDK for Python (3.8+, standard library only).

    from coopfinnetwork import CoopFinNetwork
    cfn = CoopFinNetwork(api_key="...", secret_key="...", environment="sandbox")
    s = cfn.checkout.create_session(order_id="order-1", amount="25.00", description="Order 1",
                                    success_url="https://...", error_url="https://...")

Parameter names are the API's own (snake_case), so the API documentation applies as is.
"""
from .client import (AuthenticationError, CoopFinNetwork, CoopFinNetworkError, DEFAULT_BASE_URL)

__all__ = ["CoopFinNetwork", "CoopFinNetworkError", "AuthenticationError", "DEFAULT_BASE_URL"]
__version__ = "0.1.0"
