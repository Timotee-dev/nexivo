"""
Where a host lives decides how they get paid and what currency their events use.

  Nigeria                      → Paystack,    priced in NGN (unchanged)
  Other African countries      → Flutterwave, priced in USD
  Stripe Connect countries     → Stripe,      priced in USD
  Anywhere else                → free events only until a provider covers them

A provider only counts as available when its secret key is configured, so
nothing breaks before the Flutterwave / Stripe keys are added on Render.
"""

from django.conf import settings

PAYSTACK = "paystack"
FLUTTERWAVE = "flutterwave"
STRIPE = "stripe"

# Countries where Flutterwave can create a payout subaccount to a local bank.
FLUTTERWAVE_COUNTRIES = {
    "GH": "Ghana", "KE": "Kenya", "ZA": "South Africa", "UG": "Uganda",
    "TZ": "Tanzania", "RW": "Rwanda", "ZM": "Zambia", "CM": "Cameroon",
    "CI": "Côte d'Ivoire", "SN": "Senegal", "MW": "Malawi", "EG": "Egypt",
    "ET": "Ethiopia", "SL": "Sierra Leone", "BJ": "Benin", "BF": "Burkina Faso",
    "TG": "Togo", "ML": "Mali", "GA": "Gabon", "CD": "DR Congo", "MZ": "Mozambique",
}

# Countries where Stripe Connect Express accounts can receive payouts.
STRIPE_COUNTRIES = {
    "US": "United States", "GB": "United Kingdom", "CA": "Canada", "AU": "Australia",
    "NZ": "New Zealand", "IE": "Ireland", "DE": "Germany", "FR": "France",
    "NL": "Netherlands", "BE": "Belgium", "LU": "Luxembourg", "ES": "Spain",
    "PT": "Portugal", "IT": "Italy", "AT": "Austria", "CH": "Switzerland",
    "SE": "Sweden", "NO": "Norway", "DK": "Denmark", "FI": "Finland",
    "PL": "Poland", "CZ": "Czech Republic", "SK": "Slovakia", "SI": "Slovenia",
    "HU": "Hungary", "RO": "Romania", "BG": "Bulgaria", "HR": "Croatia",
    "GR": "Greece", "CY": "Cyprus", "MT": "Malta", "EE": "Estonia",
    "LV": "Latvia", "LT": "Lithuania", "LI": "Liechtenstein", "IS": "Iceland",
    "SG": "Singapore", "HK": "Hong Kong", "JP": "Japan", "AE": "United Arab Emirates",
    "MX": "Mexico", "BR": "Brazil", "TH": "Thailand", "MY": "Malaysia", "GI": "Gibraltar",
}

# Everything else we list in the picker (host can still run free events).
OTHER_COUNTRIES = {
    "IN": "India", "PK": "Pakistan", "BD": "Bangladesh", "PH": "Philippines",
    "ID": "Indonesia", "CN": "China", "KR": "South Korea", "SA": "Saudi Arabia",
    "QA": "Qatar", "TR": "Turkey", "MA": "Morocco", "TN": "Tunisia", "DZ": "Algeria",
    "AR": "Argentina", "CL": "Chile", "CO": "Colombia", "PE": "Peru",
    "JM": "Jamaica", "TT": "Trinidad and Tobago", "LR": "Liberia", "GM": "Gambia",
    "NA": "Namibia", "BW": "Botswana", "ZW": "Zimbabwe", "AO": "Angola",
}

COUNTRIES = {"NG": "Nigeria", **FLUTTERWAVE_COUNTRIES, **STRIPE_COUNTRIES, **OTHER_COUNTRIES}

CURRENCY_SYMBOLS = {"NGN": "₦", "USD": "$"}


def normalise_country(value):
    """Accept 'NG', 'ng' or 'Nigeria'; return an ISO code ('NG' if unknown/blank)."""
    if not value:
        return "NG"
    v = str(value).strip()
    if v.upper() in COUNTRIES:
        return v.upper()
    for code, name in COUNTRIES.items():
        if name.lower() == v.lower():
            return code
    return "NG"


def provider_for(country_code):
    """Which gateway pays a host in this country (None = free events only)."""
    c = normalise_country(country_code)
    if c == "NG":
        return PAYSTACK
    if c in FLUTTERWAVE_COUNTRIES:
        return FLUTTERWAVE
    if c in STRIPE_COUNTRIES:
        return STRIPE
    return None


def currency_for(country_code):
    return "NGN" if normalise_country(country_code) == "NG" else "USD"


def provider_enabled(provider):
    key = {PAYSTACK: "PAYSTACK_SECRET_KEY", FLUTTERWAVE: "FLUTTERWAVE_SECRET_KEY",
           STRIPE: "STRIPE_SECRET_KEY"}.get(provider)
    return bool(key and getattr(settings, key, ""))


def payout_options(country_code):
    c = normalise_country(country_code)
    provider = provider_for(c)
    return {
        "country": c,
        "country_name": COUNTRIES.get(c, c),
        "provider": provider,
        "currency": currency_for(c),
        "enabled": bool(provider and provider_enabled(provider)),
    }


def country_list():
    first = [("NG", "Nigeria")]
    rest = sorted(((k, v) for k, v in COUNTRIES.items() if k != "NG"), key=lambda kv: kv[1])
    return [{"code": k, "name": v, "provider": provider_for(k)} for k, v in first + rest]
