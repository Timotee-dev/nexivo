from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework.exceptions import AuthenticationFailed

from autopilot import assistant


class OptionalJWT(JWTAuthentication):
    """Use the token when it's valid; treat an expired one as signed out instead of failing."""
    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except (InvalidToken, TokenError, AuthenticationFailed):
            return None


class AskSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000)
    email = serializers.EmailField(required=False, allow_blank=True)
    awaiting = serializers.CharField(required=False, allow_blank=True, max_length=40)
    earlier = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class ContactSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    email = serializers.EmailField()
    subject = serializers.CharField(max_length=200, required=False, allow_blank=True)
    message = serializers.CharField(max_length=2000)


class AssistantAskView(APIView):
    authentication_classes = [OptionalJWT]
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "assistant"

    def post(self, request, *args, **kwargs):
        s = AskSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        reply = assistant.handle(d["message"], user=request.user, email=d.get("email", ""),
                                 awaiting=d.get("awaiting", ""), earlier=d.get("earlier", ""))
        return Response(reply)


class AssistantContactView(APIView):
    authentication_classes = [OptionalJWT]
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "assistant_contact"

    def post(self, request, *args, **kwargs):
        s = ContactSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        text = " — ".join(x for x in [d.get("subject", ""), d["message"]] if x)
        reply = assistant.handle(text, user=request.user, email=d["email"], name=d.get("name", ""),
                                 channel="contact")
        if reply.get("awaiting"):          # it wanted an email it already has: treat as a hand-over
            reply = assistant.handle(text, user=request.user, email=d["email"], name=d.get("name", ""),
                                     awaiting=reply["awaiting"], channel="contact")
        assistant.email_reply(to=d["email"], name=d.get("name", ""), question=text, reply=reply)
        return Response(reply)
