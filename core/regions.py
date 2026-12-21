"""
Where a host lives decides how they get paid and what currency their events use.

  Nigeria                      → Paystack     (NGN)
  Other African countries      → Flutterwave  (their own currency: GHS, KES, ZAR…)
  Stripe Connect countries     → Stripe       (their own currency: GBP, EUR, USD, CAD…)
  Anywhere else                → free events only until a provider covers them

Events are always priced in the host's own currency, so nobody needs a
dollar account.

A provider only counts as available when its secret key is configured, so
nothing breaks before the Flutterwave / Stripe keys are added on Render.
"""

from django.conf import settings

PAYSTACK = "paystack"
FLUTTERWAVE = "flutterwave"
STRIPE = "stripe"

# Each country's own currency. Buyers pay, and hosts are paid out, in it.
#
# Flutterwave: African countries whose currency it can both charge and settle
# to a local bank.
FLUTTERWAVE_COUNTRIES = {
    "GH": ("Ghana", "GHS"), "KE": ("Kenya", "KES"), "ZA": ("South Africa", "ZAR"),
    "UG": ("Uganda", "UGX"), "TZ": ("Tanzania", "TZS"), "RW": ("Rwanda", "RWF"),
    "ZM": ("Zambia", "ZMW"), "MW": ("Malawi", "MWK"), "EG": ("Egypt", "EGP"),
    "CM": ("Cameroon", "XAF"), "GA": ("Gabon", "XAF"),
    "CI": ("Côte d'Ivoire", "XOF"), "SN": ("Senegal", "XOF"), "BJ": ("Benin", "XOF"),
    "BF": ("Burkina Faso", "XOF"), "TG": ("Togo", "XOF"), "ML": ("Mali", "XOF"),
}

# Stripe Connect: hosts get paid out in their own currency to their own bank.
STRIPE_COUNTRIES = {
    "US": ("United States", "USD"), "GB": ("United Kingdom", "GBP"), "CA": ("Canada", "CAD"),
    "AU": ("Australia", "AUD"), "NZ": ("New Zealand", "NZD"), "IE": ("Ireland", "EUR"),
    "DE": ("Germany", "EUR"), "FR": ("France", "EUR"), "NL": ("Netherlands", "EUR"),
    "BE": ("Belgium", "EUR"), "LU": ("Luxembourg", "EUR"), "ES": ("Spain", "EUR"),
    "PT": ("Portugal", "EUR"), "IT": ("Italy", "EUR"), "AT": ("Austria", "EUR"),
    "FI": ("Finland", "EUR"), "SK": ("Slovakia", "EUR"), "SI": ("Slovenia", "EUR"),
    "HR": ("Croatia", "EUR"), "GR": ("Greece", "EUR"), "CY": ("Cyprus", "EUR"),
    "MT": ("Malta", "EUR"), "EE": ("Estonia", "EUR"), "LV": ("Latvia", "EUR"),
    "LT": ("Lithuania", "EUR"), "BG": ("Bulgaria", "EUR"), "CH": ("Switzerland", "CHF"),
    "LI": ("Liechtenstein", "CHF"), "SE": ("Sweden", "SEK"), "NO": ("Norway", "NOK"),
    "DK": ("Denmark", "DKK"), "PL": ("Poland", "PLN"), "CZ": ("Czech Republic", "CZK"),
    "RO": ("Romania", "RON"), "SG": ("Singapore", "SGD"), "HK": ("Hong Kong", "HKD"),
    "JP": ("Japan", "JPY"), "AE": ("United Arab Emirates", "AED"), "MX": ("Mexico", "MXN"),
    "BR": ("Brazil", "BRL"), "TH": ("Thailand", "THB"), "MY": ("Malaysia", "MYR"),
    "GI": ("Gibraltar", "GBP"),
}

# Listed so hosts can sign up and run free events; paid tickets come later.
OTHER_COUNTRIES = {
    "IN": ("India", "INR"), "PK": ("Pakistan", "PKR"), "BD": ("Bangladesh", "BDT"),
    "PH": ("Philippines", "PHP"), "ID": ("Indonesia", "IDR"), "CN": ("China", "CNY"),
    "KR": ("South Korea", "KRW"), "SA": ("Saudi Arabia", "SAR"), "QA": ("Qatar", "QAR"),
    "TR": ("Turkey", "TRY"), "MA": ("Morocco", "MAD"), "TN": ("Tunisia", "TND"),
    "DZ": ("Algeria", "DZD"), "AR": ("Argentina", "ARS"), "CL": ("Chile", "CLP"),
    "CO": ("Colombia", "COP"), "PE": ("Peru", "PEN"), "JM": ("Jamaica", "JMD"),
    "TT": ("Trinidad and Tobago", "TTD"), "LR": ("Liberia", "LRD"), "GM": ("Gambia", "GMD"),
    "NA": ("Namibia", "NAD"), "BW": ("Botswana", "BWP"), "ZW": ("Zimbabwe", "USD"),
    "AO": ("Angola", "AOA"), "ET": ("Ethiopia", "ETB"), "SL": ("Sierra Leone", "SLE"),
    "CD": ("DR Congo", "CDF"), "MZ": ("Mozambique", "MZN"), "HU": ("Hungary", "HUF"),
    "IS": ("Iceland", "ISK"),
}

_ALL = {"NG": ("Nigeria", "NGN"), **FLUTTERWAVE_COUNTRIES, **STRIPE_COUNTRIES, **OTHER_COUNTRIES}
COUNTRIES = {code: name for code, (name, _cur) in _ALL.items()}
COUNTRY_CURRENCY = {code: cur for code, (_name, cur) in _ALL.items()}

CURRENCY_SYMBOLS = {
    "NGN": "₦", "USD": "$", "GBP": "£", "EUR": "€", "GHS": "GH₵", "KES": "KSh ",
    "ZAR": "R", "UGX": "USh ", "TZS": "TSh ", "RWF": "RF ", "ZMW": "K", "MWK": "MK ",
    "EGP": "E£", "XAF": "FCFA ", "XOF": "CFA ", "CAD": "CA$", "AUD": "A$", "NZD": "NZ$",
    "CHF": "CHF ", "SEK": "kr ", "NOK": "kr ", "DKK": "kr ", "PLN": "zł ", "CZK": "Kč ",
    "RON": "lei ", "SGD": "S$", "HKD": "HK$", "JPY": "¥", "AED": "AED ", "MXN": "MX$",
    "BRL": "R$", "THB": "฿", "MYR": "RM ", "INR": "₹",
}

# Currencies with no minor unit at the card networks (Stripe charges these as whole numbers).
ZERO_DECIMAL = {"JPY", "KRW", "XAF", "XOF", "UGX", "RWF", "CLP", "VND", "ISK"}


def symbol(currency):
    c = (currency or "NGN").upper()
    return CURRENCY_SYMBOLS.get(c, c + " ")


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
    """The host's own currency, e.g. GHS for Ghana, GBP for the UK."""
    return COUNTRY_CURRENCY.get(normalise_country(country_code), "USD")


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
    return [{"code": k, "name": v, "provider": provider_for(k), "currency": COUNTRY_CURRENCY[k]}
            for k, v in first + rest]
