"""
Stripe adapter, used primarily for international cards. Split payment via
Stripe Connect: a Checkout Session is created with `payment_intent_data.
application_fee_amount` (our commission) and `transfer_data.destination`
(the host's connected account), so Stripe auto-splits the settlement —
the host's connected account receives the ticket revenue minus our fee,
and our platform account receives the fee directly.
"""

from decimal import Decimal

import stripe
from django.conf import settings

from payments.gateways.base import BaseGatewayClient, GatewayError


def _minor(amount, currency):
    """Stripe wants the smallest unit: cents for GBP/EUR/USD, whole yen for JPY."""
    from core.regions import ZERO_DECIMAL
    factor = 1 if (currency or "").upper() in ZERO_DECIMAL else 100
    return int((Decimal(amount) * factor).to_integral_value())


def _major(amount_minor, currency):
    from core.regions import ZERO_DECIMAL
    factor = 1 if (currency or "").upper() in ZERO_DECIMAL else 100
    return Decimal(amount_minor) / factor


class StripeClient(BaseGatewayClient):
    name = "stripe"

    def __init__(self):
        stripe.api_key = settings.STRIPE_SECRET_KEY
        self.webhook_secret = settings.STRIPE_WEBHOOK_SECRET

    def initialize_transaction(self, *, reference, amount, currency, email, callback_url, metadata, connected_account_id=None, commission_amount=None):
        amount_minor = _minor(amount, currency)
        try:
            session_kwargs = {
                "mode": "payment",
                "payment_method_types": ["card"],
                "customer_email": email,
                "client_reference_id": reference,
                "metadata": metadata,
                "line_items": [{
                    "price_data": {
                        "currency": currency.lower(),
                        "unit_amount": amount_minor,
                        "product_data": {"name": f"Nexivo booking {reference}"},
                    },
                    "quantity": 1,
                }],
                "success_url": f"{callback_url}?status=success&reference={reference}",
                "cancel_url": f"{callback_url}?status=cancelled&reference={reference}",
            }
            if connected_account_id and commission_amount is not None:
                session_kwargs["payment_intent_data"] = {
                    "application_fee_amount": _minor(commission_amount, currency),
                    "transfer_data": {"destination": connected_account_id},
                }
            session = stripe.checkout.Session.create(**session_kwargs)
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe error: {exc}") from exc

        return {"checkout_url": session.url, "session_id": session.id, "raw": session}

    def verify_transaction(self, *, reference):
        # The Checkout Session id is saved on the payment when it starts, so we
        # fetch that exact session instead of searching through all of them.
        from payments.models import Payment
        session_id = (Payment.objects.filter(gateway_reference=reference, gateway="stripe")
                      .values_list("authorization_data", flat=True).first() or {}).get("session_id")
        try:
            matched = stripe.checkout.Session.retrieve(session_id) if session_id else None
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe verify failed: {exc}") from exc

        if not matched:
            return {"status": "pending", "amount": Decimal("0"), "currency": "usd", "gateway_transaction_id": "", "raw": {}}

        status_map = {"complete": "success", "expired": "failed", "open": "pending"}
        status = status_map.get(matched.status, "pending")
        if status == "success" and getattr(matched, "payment_status", "paid") != "paid":
            status = "pending"   # complete but money not captured yet
        return {
            "status": status,
            "amount": _major(matched.amount_total or 0, matched.currency),
            "currency": matched.currency,
            "gateway_transaction_id": matched.payment_intent or matched.id,
            "raw": matched,
        }

    def create_subaccount(self, *, host_profile):
        try:
            account = stripe.Account.create(
                type="express",
                country=(getattr(host_profile, "country_code", "") or "US").upper(),
                email=host_profile.user.email,
                capabilities={"transfers": {"requested": True}, "card_payments": {"requested": True}},
                business_profile={"name": host_profile.business_name or None,
                                  "product_description": "Event tickets sold on Nexivo"},
            )
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe Connect account creation failed: {exc}") from exc
        return {"subaccount_code": account.id, "raw": account}

    def onboarding_link(self, *, account_id, refresh_url, return_url):
        """Stripe-hosted page where the host adds their bank and ID."""
        try:
            link = stripe.AccountLink.create(account=account_id, refresh_url=refresh_url,
                                             return_url=return_url, type="account_onboarding")
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe onboarding link failed: {exc}") from exc
        return link.url

    def account_ready(self, *, account_id):
        """True once Stripe lets this host take card payments and receive payouts."""
        try:
            acct = stripe.Account.retrieve(account_id)
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe account check failed: {exc}") from exc
        return bool(acct.charges_enabled and acct.payouts_enabled)

    def initiate_refund(self, *, gateway_transaction_id, amount):
        try:
            kwargs = {"payment_intent": gateway_transaction_id}
            if amount is not None:
                currency = stripe.PaymentIntent.retrieve(gateway_transaction_id).currency
                kwargs["amount"] = _minor(amount, currency)
            refund = stripe.Refund.create(**kwargs)
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe refund failed: {exc}") from exc
        return {"gateway_refund_id": refund.id, "status": refund.status, "raw": refund}

    def verify_webhook_signature(self, *, payload_body: bytes, headers: dict) -> bool:
        signature = headers.get("stripe-signature") or headers.get("Stripe-Signature")
        if not signature:
            return False
        try:
            stripe.Webhook.construct_event(payload_body, signature, self.webhook_secret)
            return True
        except (stripe.error.SignatureVerificationError, ValueError):
            return False

    def list_transactions(self, *, from_date, to_date):
        import time
        try:
            charges = stripe.Charge.list(
                created={"gte": int(time.mktime(from_date.timetuple())), "lte": int(time.mktime(to_date.timetuple()))},
                limit=100,
            )
        except stripe.error.StripeError as exc:
            raise GatewayError(f"Stripe list_transactions failed: {exc}") from exc
        return charges.data
