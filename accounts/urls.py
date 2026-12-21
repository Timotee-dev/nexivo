from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from accounts.views import (
    AppleOAuthView,
    CaptchaVerifyView,
    ChangePasswordView,
    DeleteAccountView,
    GoogleOAuthView,
    HostProfileView,
    LoginView,
    LogoutView,
    MeView,
    RegisterView,
    SubmitBankAccountView,
    BankListView,
    PayoutCountryView,
    CountryListView,
    StripeOnboardView,
)

app_name = "accounts"

urlpatterns = [
    # Auth
    path("register/",            RegisterView.as_view(),      name="register"),
    path("login/",               LoginView.as_view(),         name="login"),
    path("logout/",              LogoutView.as_view(),        name="logout"),
    path("token/refresh/",       TokenRefreshView.as_view(),  name="token_refresh"),
    # Profile
    path("me/",                  MeView.as_view(),            name="me"),
    path("change-password/",     ChangePasswordView.as_view(), name="change_password"),
    path("account/",             DeleteAccountView.as_view(),  name="delete_account"),
    # Host
    path("host-profile/",        HostProfileView.as_view(),   name="host_profile"),
    path("host-profile/bank-account/", SubmitBankAccountView.as_view(), name="bank_account"),
    path("banks/", BankListView.as_view(), name="bank_list"),
    path("payout-country/", PayoutCountryView.as_view(), name="payout_country"),
    path("countries/", CountryListView.as_view(), name="country_list"),
    path("stripe/onboard/", StripeOnboardView.as_view(), name="stripe_onboard"),
    # Security
    path("captcha-verify/",      CaptchaVerifyView.as_view(), name="captcha_verify"),
    # OAuth
    path("oauth/google/",        GoogleOAuthView.as_view(),   name="oauth_google"),
    path("oauth/apple/",         AppleOAuthView.as_view(),    name="oauth_apple"),
]