"""
Background task entry points for the payments app.
"""

import logging
from django.conf import settings

logger = logging.getLogger("nexivo")


def create_host_subaccounts(host_profile_id):
    """
    Creates the payout account for a host who has just submitted bank details,
    with the provider that serves the host's country (core.regions):
    Paystack for Nigeria, Flutterwave for other African countries.
    Stripe hosts onboard on Stripe's own page instead (start_stripe_onboarding).
    Returns {"ok": bool, "error": str|None}.
    """
    from accounts.models import HostProfile
    from core.regions import FLUTTERWAVE, PAYSTACK, provider_enabled, provider_for
    from payments.gateways.base import GatewayError

    try:
        profile = HostProfile.objects.get(pk=host_profile_id)
    except HostProfile.DoesNotExist:
        logger.error("create_host_subaccounts: HostProfile %s not found", host_profile_id)
        return {"ok": False, "error": "Host profile not found."}

    if not profile.bank_code or not profile.account_number:
        logger.warning("create_host_subaccounts: profile %s missing bank details", host_profile_id)
        return {"ok": False, "error": "Bank details are missing."}

    provider = provider_for(profile.country_code)
    if provider not in (PAYSTACK, FLUTTERWAVE):
        return {"ok": False, "error": "Bank payouts aren't available for this country."}
    if not provider_enabled(provider):
        return {"ok": False, "error": f"Payouts via {provider.title()} aren't switched on yet."}

    error = None
    code = None
    try:
        # A host who already has a payout subaccount gets it UPDATED with the new
        # bank details. Creating a second one split money across two accounts.
        if provider == PAYSTACK:
            from payments.gateways.paystack import PaystackClient
            client, existing = PaystackClient(), profile.paystack_subaccount_code
        else:
            from payments.gateways.flutterwave import FlutterwaveClient
            client, existing = FlutterwaveClient(), profile.flutterwave_subaccount_id
        if existing:
            code = client.update_subaccount(subaccount_code=existing, host_profile=profile).get("subaccount_code")
        else:
            code = client.create_subaccount(host_profile=profile).get("subaccount_code")
        if not code:
            error = f"{provider.title()} did not return a payout account."
    except GatewayError as exc:
        error = _paystack_message(exc)
        logger.error("Failed to create %s subaccount for host_profile=%s: %s", provider, host_profile_id, exc)
    except Exception:
        error = f"Could not reach {provider.title()}. Please try again."
        logger.exception("Unexpected error creating %s subaccount for host_profile=%s", provider, host_profile_id)

    if code:
        if provider == PAYSTACK:
            profile.paystack_subaccount_code = code
        else:
            profile.flutterwave_subaccount_id = code
        profile.bank_details_verified = True
        logger.info("Created %s subaccount for host_profile=%s: %s", provider, host_profile_id, code)

    profile.save(update_fields=[
        "paystack_subaccount_code", "flutterwave_subaccount_id",
        "bank_details_verified",
    ])
    profile.refresh_paid_ticket_eligibility()
    return {"ok": bool(code), "error": error}


def _paystack_message(exc):
    """Pull the gateway's human message out of 'Paystack error 400: {...}'."""
    import json
    text = str(exc)
    try:
        return json.loads(text[text.index("{"):]).get("message") or text
    except Exception:
        return "These bank details were rejected. Check the bank and account number."