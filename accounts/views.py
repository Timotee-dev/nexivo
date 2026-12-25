"""
Authentication views for Nexivo.
Handles registration, login (email or phone), JWT, OAuth (Google/Apple),
and bank account submission.
"""

from django.conf import settings
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import AuditLog, HostProfile, User
from accounts.serializers import (
    BankAccountSerializer,
    ChangePasswordSerializer,
    EmailOrPhoneLoginSerializer,
    HostProfileSerializer,
    RegisterSerializer,
    UserSerializer,
)


# ── Helpers ────────────────────────────────────────────────────────────────

def _tokens_for_user(user):
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role
    refresh["email"] = user.email
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def _client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


# ── Auth ───────────────────────────────────────────────────────────────────

class RegisterView(generics.CreateAPIView):
    """POST /api/v1/auth/register/"""

    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        tokens = _tokens_for_user(user)
        return Response(
            {"user": UserSerializer(user).data, **tokens},
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    """POST /api/v1/auth/login/ — email or phone number + password."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = EmailOrPhoneLoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        user.last_login_ip = _client_ip(request)
        user.last_login = timezone.now()
        user.save(update_fields=["last_login_ip", "last_login"])

        AuditLog.objects.create(
            actor=user,
            action=AuditLog.Action.LOGIN,
            target_model="User",
            target_id=str(user.id),
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:512],
        )

        return Response({"user": UserSerializer(user).data, **_tokens_for_user(user)})


class LogoutView(APIView):
    """POST /api/v1/auth/logout/ — blacklists the supplied refresh token."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        refresh_token = request.data.get("refresh")
        if not refresh_token:
            return Response({"detail": "Refresh token required."}, status=400)
        try:
            token = RefreshToken(refresh_token)
            token.blacklist()
        except Exception:
            return Response({"detail": "Invalid or already-blacklisted token."}, status=400)

        AuditLog.objects.create(
            actor=request.user,
            action=AuditLog.Action.LOGOUT,
            target_model="User",
            target_id=str(request.user.id),
        )
        return Response({"detail": "Logged out successfully."}, status=205)


class MeView(generics.RetrieveUpdateAPIView):
    """GET / PATCH /api/v1/auth/me/"""

    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user


class ChangePasswordView(APIView):
    """POST /api/v1/auth/change-password/"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = request.user
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        AuditLog.objects.create(
            actor=user, action=AuditLog.Action.PASSWORD_CHANGE,
            target_model="User", target_id=str(user.id),
        )
        return Response({"detail": "Password updated."})


# ── Host profile ──────────────────────────────────────────────────────────

class HostProfileView(generics.RetrieveUpdateAPIView):
    """GET / PATCH /api/v1/auth/host-profile/"""

    serializer_class = HostProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        profile, _ = HostProfile.objects.get_or_create(user=self.request.user)
        return profile


class SubmitBankAccountView(APIView):
    """POST /api/v1/auth/host-profile/bank-account/"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not request.user.is_host:
            return Response({"detail": "Only hosts can add bank details."}, status=403)

        serializer = BankAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile, _ = HostProfile.objects.get_or_create(user=request.user)
        # Keep the old details: if the gateway rejects the new ones, the host's
        # existing payout account carries on working instead of being cut off.
        previous = {f: getattr(profile, f) for f in ("bank_name", "bank_code", "account_number",
                                                      "account_name", "bank_details_verified")}
        for field, value in serializer.validated_data.items():
            setattr(profile, field, value)
        profile.bank_details_verified = False
        profile.save()

        from core.regions import STRIPE, payout_options
        from payments.tasks import create_host_subaccounts
        opts = payout_options(profile.country_code)
        if opts["provider"] == STRIPE:
            return Response({"detail": "Hosts in your country connect payouts with Stripe instead. "
                                       "Use 'Connect with Stripe'."}, status=400)
        outcome = create_host_subaccounts(profile.id) or {}
        if not outcome.get("ok") and previous["bank_details_verified"]:
            profile.refresh_from_db()
            for f, v in previous.items():
                setattr(profile, f, v)
            profile.save()
            profile.refresh_paid_ticket_eligibility()

        # Tell the host straight away if the gateway rejected the details,
        # instead of "verification in progress" while nothing is happening.
        if opts["enabled"] and not outcome.get("ok"):
            return Response({"detail": f"{(opts['provider'] or 'The gateway').title()} could not verify "
                                       f"this account: {outcome.get('error') or 'please check the bank and account number.'}"},
                            status=400)
        if not opts["enabled"]:
            return Response({"detail": "Bank details saved. Paid tickets for your country will switch on "
                                       "soon; you can run free events now."}, status=202)

        return Response({"detail": "Bank account verified. You can now sell paid tickets."}, status=202)


class BankListView(APIView):
    """
    GET /api/v1/auth/banks/[?country=GH] — banks exactly as the payout gateway
    names and codes them: Paystack for Nigeria, Flutterwave elsewhere in Africa.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.core.cache import cache
        from core.regions import FLUTTERWAVE, normalise_country, provider_for
        country = normalise_country(request.query_params.get("country") or "NG")
        key = f"banks_{country}"
        banks = cache.get(key)
        if not banks:
            try:
                if country == "NG":
                    from payments.gateways.paystack import PaystackClient
                    banks = PaystackClient().list_banks()
                elif provider_for(country) == FLUTTERWAVE:
                    from payments.gateways.flutterwave import FlutterwaveClient
                    banks = FlutterwaveClient().list_banks(country)
                else:
                    banks = []
                if banks:
                    cache.set(key, banks, 60 * 60 * 24)
            except Exception:
                banks = []
        return Response(banks)


class CountryListView(APIView):
    """GET /api/v1/auth/countries/ — public list for the host sign-up form."""

    permission_classes = [AllowAny]

    def get(self, request):
        from core.regions import country_list
        return Response(country_list())


class PayoutCountryView(APIView):
    """
    GET  /api/v1/auth/payout-country/ — the host's country, how they get paid, and the country list.
    POST /api/v1/auth/payout-country/ {"country": "GH"} — set it (before any paid sales).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.regions import country_list, payout_options
        profile, _ = HostProfile.objects.get_or_create(user=request.user)
        return Response({**payout_options(profile.country_code),
                         "has_payout_account": profile.can_sell_paid_tickets,
                         "countries": country_list()})

    def post(self, request):
        from bookings.models import Booking
        from core.regions import COUNTRIES, payout_options
        if not request.user.is_host:
            return Response({"detail": "Only hosts can set a payout country."}, status=403)
        code = str(request.data.get("country", "")).upper()
        if code not in COUNTRIES:
            return Response({"detail": "Choose a country from the list."}, status=400)
        profile, _ = HostProfile.objects.get_or_create(user=request.user)
        if code != profile.country_code:
            sold = Booking.objects.filter(event__host=request.user, status=Booking.Status.CONFIRMED,
                                          total_amount__gt=0).exists()
            if sold:
                return Response({"detail": "You've already sold paid tickets, so your payout country "
                                           "can't change here. Contact Nexivo support."}, status=400)
            profile.country_code = code
            # A payout account belongs to one country; start fresh in the new one.
            profile.bank_name = profile.bank_code = profile.account_number = profile.account_name = None
            profile.paystack_subaccount_code = profile.flutterwave_subaccount_id = None
            profile.stripe_connect_account_id = None
            profile.bank_details_verified = False
            profile.save()
            profile.refresh_paid_ticket_eligibility()
            from core.regions import currency_for
            from events.models import TicketType
            TicketType.objects.filter(event__host=request.user).update(currency=currency_for(code))
            try:
                from django.core.cache import cache
                cache.clear()   # cached event pages show the old currency
            except Exception:
                pass
        return Response({**payout_options(profile.country_code),
                         "has_payout_account": profile.can_sell_paid_tickets})


class StripeOnboardView(APIView):
    """
    POST /api/v1/auth/stripe/onboard/ — returns a Stripe page link where the host adds bank + ID.
    GET  /api/v1/auth/stripe/onboard/ — checks Stripe; switches paid tickets on once ready.
    """

    permission_classes = [IsAuthenticated]

    def _profile(self, request):
        from core.regions import STRIPE, payout_options
        if not request.user.is_host:
            return None, Response({"detail": "Only hosts can connect payouts."}, status=403)
        profile, _ = HostProfile.objects.get_or_create(user=request.user)
        opts = payout_options(profile.country_code)
        if opts["provider"] != STRIPE:
            return None, Response({"detail": "Stripe payouts aren't used for your country."}, status=400)
        if not opts["enabled"]:
            return None, Response({"detail": "Stripe payouts aren't switched on yet. You can run free events now."},
                                  status=400)
        return profile, None

    def post(self, request):
        from django.conf import settings as dj_settings
        from payments.gateways.base import GatewayError
        from payments.gateways.stripe_gateway import StripeClient
        profile, err = self._profile(request)
        if err:
            return err
        client = StripeClient()
        try:
            if not profile.stripe_connect_account_id:
                profile.stripe_connect_account_id = client.create_subaccount(host_profile=profile)["subaccount_code"]
                profile.save(update_fields=["stripe_connect_account_id"])
            base = dj_settings.FRONTEND_URL.rstrip("/")
            url = client.onboarding_link(account_id=profile.stripe_connect_account_id,
                                         refresh_url=f"{base}/auth/setup-bank/?stripe=retry",
                                         return_url=f"{base}/auth/setup-bank/?stripe=done")
        except GatewayError as exc:
            return Response({"detail": f"Stripe: {exc}"}, status=400)
        return Response({"url": url})

    def get(self, request):
        from payments.gateways.base import GatewayError
        from payments.gateways.stripe_gateway import StripeClient
        profile, err = self._profile(request)
        if err:
            return err
        if not profile.stripe_connect_account_id:
            return Response({"ready": False})
        try:
            ready = StripeClient().account_ready(account_id=profile.stripe_connect_account_id)
        except GatewayError as exc:
            return Response({"detail": f"Stripe: {exc}"}, status=400)
        if ready != profile.bank_details_verified:
            profile.bank_details_verified = ready
            profile.save(update_fields=["bank_details_verified"])
        profile.refresh_paid_ticket_eligibility()
        return Response({"ready": ready, "has_payout_account": profile.can_sell_paid_tickets})


# ── CAPTCHA ────────────────────────────────────────────────────────────────

class CaptchaVerifyView(APIView):
    """POST /api/v1/auth/captcha-verify/"""

    permission_classes = [AllowAny]

    def post(self, request):
        from core.security import verify_captcha
        token = request.data.get("captcha_token", "")
        ip = _client_ip(request)
        if not verify_captcha(token, ip):
            return Response({"detail": "CAPTCHA verification failed."}, status=400)

        import secrets
        from django.core.cache import cache
        verified_token = secrets.token_hex(16)
        cache.set(f"captcha_ok:{verified_token}", True, timeout=300)
        return Response({"verified": True, "token": verified_token})


# ── Google OAuth ───────────────────────────────────────────────────────────

class GoogleOAuthView(APIView):
    """
    POST /api/v1/auth/oauth/google/
    Accepts {"id_token": "..."} from the Google Sign-In button, or
    {"code": "...", "redirect_uri": "..."} from the code flow.
    """

    permission_classes = [AllowAny]

    def post(self, request):
        from accounts.oauth import (
            exchange_google_code,
            find_or_create_social_user,
            verify_google_id_token,
        )

        id_token = request.data.get("id_token")
        code = request.data.get("code")
        role = request.data.get("role", "customer")

        if id_token:
            payload = verify_google_id_token(id_token)
        elif code:
            redirect_uri = request.data.get(
                "redirect_uri",
                f"{settings.FRONTEND_URL}/auth/callback/google/",
            )
            payload = exchange_google_code(code, redirect_uri)
        else:
            return Response({"detail": "Provide id_token or code."}, status=400)

        if not payload:
            return Response({"detail": "Google authentication failed."}, status=401)

        user, created = find_or_create_social_user(
            provider="google",
            provider_id=str(payload.get("sub") or payload.get("id", "")),
            email=payload.get("email", ""),
            first_name=payload.get("given_name", ""),
            last_name=payload.get("family_name", ""),
            avatar_url=payload.get("picture", ""),
            role=role,
        )

        if not user.is_account_active:
            return Response({"detail": f"Account is {user.status}."}, status=403)

        return Response(
            {"user": UserSerializer(user).data, **_tokens_for_user(user), "created": created},
            status=201 if created else 200,
        )


# ── Apple OAuth ────────────────────────────────────────────────────────────

class AppleOAuthView(APIView):
    """POST /api/v1/auth/oauth/apple/"""

    permission_classes = [AllowAny]

    def post(self, request):
        from accounts.oauth import find_or_create_social_user, verify_apple_token

        identity_token = request.data.get("identity_token")
        user_data = request.data.get("user", {})
        role = request.data.get("role", "customer")

        if not identity_token:
            return Response({"detail": "identity_token is required."}, status=400)

        payload = verify_apple_token(identity_token)
        if not payload:
            return Response({"detail": "Apple authentication failed."}, status=401)

        name_data = user_data.get("name", {})
        user, created = find_or_create_social_user(
            provider="apple",
            provider_id=payload["sub"],
            email=payload.get("email", ""),
            first_name=name_data.get("firstName", ""),
            last_name=name_data.get("lastName", ""),
            role=role,
        )

        if not user.is_account_active:
            return Response({"detail": f"Account is {user.status}."}, status=403)

        return Response(
            {"user": UserSerializer(user).data, **_tokens_for_user(user), "created": created},
            status=201 if created else 200,
        )
        
        # Add this to accounts/views.py (at the bottom, before the last line)

class DeleteAccountView(APIView):
    """
    DELETE /api/v1/auth/account/
    Permanently deletes the authenticated user's account.
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        user = request.user
        # Log out first
        try:
            from rest_framework_simplejwt.tokens import RefreshToken
            refresh = request.data.get('refresh')
            if refresh:
                token = RefreshToken(refresh)
                token.blacklist()
        except Exception:
            pass
        # Someone who has bought tickets or run paid events can't be erased:
        # that would delete paid tickets and payment records (and, for a
        # host, every buyer's booking). Their account is closed instead —
        # they can't sign in, and the records the money trail needs stay.
        from django.db.models import ProtectedError
        from django.db import transaction
        try:
            with transaction.atomic():
                user.delete()
        except ProtectedError:
            user.is_active = False
            user.save(update_fields=["is_active"])
            return Response(
                {"detail": "Your account has been closed. Records of tickets "
                           "and payments are kept so existing tickets stay valid."},
                status=200,
            )
        return Response({"detail": "Account deleted successfully."}, status=204)