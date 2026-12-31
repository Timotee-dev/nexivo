"""
The assistant's conversation logic: understand, act, answer, and hand over
to a person when it should.

Each reply is a dict:
  text      what to show the user
  awaiting  set to an intent when the assistant asked for an email; the chat
            sends it back with the next message so the conversation continues
  escalated True when the case was emailed to the Nexivo team
"""
import logging

from django.utils import timezone

from autopilot import actions, brain
from autopilot.knowledge import FALLBACK, FALLBACK_ASK, INTENTS, SUGGESTIONS

logger = logging.getLogger("nexivo.autopilot")

HOST_INTENTS = {"payout_missing", "payout_when", "publish_event", "bank_setup", "create_event", "scanner",
                "edit_event", "cancel_event"}


def _escalate(conv, extra=""):
    from notifications.channels.email_channel import send_email
    ctx = {
        "name": conv.name or (conv.user.get_full_name() if conv.user else "") or "—",
        "email": conv.email or "—",
        "account": f"{conv.user.email} ({conv.user.role})" if conv.user else "Not signed in",
        "message": conv.message,
        "intent": conv.intent or "not understood",
        "confidence": f"{conv.confidence:.0%}",
        "action": conv.action or "none",
        "answer": conv.answer,
        "extra": extra,
        "channel": conv.get_channel_display(),
        "when": timezone.localtime(conv.created_at or timezone.now()).strftime("%a %d %b, %I:%M %p"),
    }
    for to in actions.alert_recipients():
        ok, err = send_email(to_email=to, subject=f"🙋 Nexivo support: {conv.message[:60]}", body="",
                             template="emails/autopilot_support_escalation.html", context=ctx)
        if not ok:
            logger.warning("Support escalation to %s failed: %s", to, err)


def handle(message, *, user=None, email="", name="", awaiting="", earlier="", channel="chat"):
    from autopilot.models import SupportConversation

    message = (message or "").strip()[:2000]
    earlier = (earlier or "").strip()[:2000]
    u = brain.understand(message)
    signed_in = bool(user and user.is_authenticated)
    email = (u["email"] or (email or "").strip().lower() or (user.email.lower() if signed_in else ""))[:254]

    intent = u["intent"]
    # A buyer asking about "money" or "drop" most likely means their ticket, not a host payout.
    is_host = signed_in and getattr(user, "is_host", False)
    if intent in HOST_INTENTS and not is_host and len(u["ranked"]) > 1:
        alt, alt_score = u["ranked"][1]
        if alt not in HOST_INTENTS and u["confidence"] - alt_score < 0.15 and alt_score >= brain.MIN_CONFIDENCE:
            intent = alt
    # "kemi@gmail.com" on its own answers the question we just asked.
    if awaiting in INTENTS and (not intent or (u["email"] and len(message.split()) <= 4)):
        intent = awaiting
    if awaiting == "__fallback__" and u["email"] and len(message.split()) <= 4:
        intent = ""
    if awaiting and earlier and len(message.split()) <= 4:
        message = f"{earlier}\n(reply: {message})"

    conv = SupportConversation(channel=channel, user=user if signed_in else None, name=name[:120],
                               email=email, message=message, intent=intent, confidence=u["confidence"])
    spec = INTENTS.get(intent, {})
    escalate = bool(spec.get("escalate")) or not intent
    if spec.get("escalate_if_negative") and brain.sounds_negative(message):
        escalate = True

    result = None
    act = spec.get("action")
    if act:
        fn = actions.ACTIONS[act]
        if act in ("resend_tickets", "recheck_payment"):
            if not email:
                return _reply(conv, spec["ask"], awaiting=intent, save=False)
            result = fn(email=email, user=user)
        else:
            result = fn(user=user)

    if result:
        text, conv.action = result["text"], result.get("action", "")
        escalate = escalate or bool(result.get("escalate"))
        if act in ("host_drafts",) and not result.get("escalate"):
            escalate = False
        if act == "host_payouts" and not result.get("escalate"):
            escalate = False
    elif intent:
        text = spec.get("answer", "")
    else:
        text = FALLBACK

    if escalate and not email:
        return _reply(conv, spec.get("ask") or FALLBACK_ASK, awaiting=intent or "__fallback__", save=False)

    conv.answer = text
    conv.escalated = escalate
    conv.save()
    if escalate:
        try:
            _escalate(conv)
        except Exception as exc:
            logger.warning("Escalation failed: %s", exc)
    return _reply(conv, text, escalated=escalate)


def _reply(conv, text, awaiting="", escalated=False, save=True):
    return {
        "text": text,
        "intent": conv.intent,
        "awaiting": awaiting,
        "escalated": escalated,
        "suggestions": SUGGESTIONS if conv.intent in ("", "greet") and not awaiting else [],
    }


def email_reply(*, to, name, question, reply):
    """Email the person the assistant's answer to their contact-form message."""
    from notifications.channels.email_channel import send_email
    ctx = {"name": name or "there", "question": question, "answer": reply["text"],
           "escalated": reply.get("escalated", False)}
    ok, err = send_email(to_email=to, subject="Re: your message to Nexivo", body="",
                         template="emails/autopilot_support_reply.html", context=ctx)
    if not ok:
        logger.warning("Support reply to %s failed: %s", to, err)
