"""
Emails organisers the finder found: one personal email, one follow-up four
days later if they haven't replied, then it stops. It also stops the moment
they reply, sign up on Nexivo, or click "don't email me again".

Who the emails come from (the first one that's set up is used):
  SCOUT_GMAIL_CLIENT_ID / _CLIENT_SECRET / _REFRESH_TOKEN
        Sends from your own Gmail through Google's API. Best: it lands like a
        normal email from a person, replies come straight to your inbox, and
        the finder can see who replied.
  SCOUT_BREVO_API_KEY (+ SCOUT_FROM_EMAIL)
        A *separate* Brevo account. Never the key Nexivo uses for tickets:
        if cold emails ever got that account suspended, buyers would stop
        getting tickets, so the finder refuses to use it.
With neither, nothing is sent; leads pile up on the leads page for you.

Limits: SCOUT_DAILY_LIMIT emails a day (default 30), Monday to Saturday,
9 AM to 6 PM in the organiser's own time zone.
"""
import base64
import logging
from datetime import timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger("nexivo.scout")

TZ = {"NG": "Africa/Lagos", "GH": "Africa/Accra", "KE": "Africa/Nairobi", "RW": "Africa/Kigali",
      "ZA": "Africa/Johannesburg", "GB": "Europe/London", "US": "America/Chicago", "CA": "America/Toronto"}
FOLLOW_UP_AFTER = timedelta(days=4)


# ── senders ──────────────────────────────────────────────────────────────

class GmailSender:
    name = "gmail"

    def __init__(self):
        self._token = None

    @staticmethod
    def configured():
        return all(getattr(settings, k, "") for k in
                   ("SCOUT_GMAIL_CLIENT_ID", "SCOUT_GMAIL_CLIENT_SECRET", "SCOUT_GMAIL_REFRESH_TOKEN"))

    def _access(self):
        if not self._token:
            r = requests.post("https://oauth2.googleapis.com/token", timeout=15, data={
                "client_id": settings.SCOUT_GMAIL_CLIENT_ID, "client_secret": settings.SCOUT_GMAIL_CLIENT_SECRET,
                "refresh_token": settings.SCOUT_GMAIL_REFRESH_TOKEN, "grant_type": "refresh_token"})
            r.raise_for_status()
            self._token = r.json()["access_token"]
        return {"Authorization": f"Bearer {self._token}"}

    def send(self, *, to, subject, text, html, unsubscribe_url):
        msg = EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        msg.set_content(text)
        msg.add_alternative(html, subtype="html")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        r = requests.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", timeout=20,
                          headers=self._access(), json={"raw": raw})
        if r.status_code >= 400:
            return False, f"gmail {r.status_code}: {r.text[:200]}"
        return True, ""

    def has_replied(self, email, since):
        q = f"from:{email} after:{since:%Y/%m/%d}"
        r = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", timeout=15,
                         headers=self._access(), params={"q": q, "maxResults": 1})
        r.raise_for_status()
        return bool(r.json().get("messages"))


class BrevoSender:
    name = "brevo"

    @staticmethod
    def configured():
        key = getattr(settings, "SCOUT_BREVO_API_KEY", "")
        return bool(key) and key != getattr(settings, "BREVO_API_KEY", "")

    def send(self, *, to, subject, text, html, unsubscribe_url):
        sender = getattr(settings, "SCOUT_FROM_EMAIL", "") or getattr(settings, "DEFAULT_FROM_EMAIL", "")
        r = requests.post("https://api.brevo.com/v3/smtp/email", timeout=20,
                          headers={"api-key": settings.SCOUT_BREVO_API_KEY, "Content-Type": "application/json"},
                          json={"sender": {"name": "Nexora from Nexivo", "email": sender},
                                "to": [{"email": to}],
                                "replyTo": {"email": getattr(settings, "SCOUT_REPLY_TO", "") or sender},
                                "subject": subject, "htmlContent": html, "textContent": text,
                                "headers": {"List-Unsubscribe": f"<{unsubscribe_url}>"}})
        if r.status_code >= 400:
            return False, f"brevo {r.status_code}: {r.text[:200]}"
        return True, ""

    def has_replied(self, email, since):
        return False          # replies go to your inbox; mark them on the leads page


def get_sender():
    for cls in (GmailSender, BrevoSender):
        if cls.configured():
            return cls()
    return None


# ── the emails ───────────────────────────────────────────────────────────

def _site():
    return settings.FRONTEND_URL.rstrip("/")


def _personal_line(lead):
    hint = (lead.event_hint or "").strip()
    if hint and "instagram" not in hint.lower() and len(hint) <= 90:
        return f"I came across {hint} and thought Nexivo could make selling tickets for it a lot easier."
    who = lead.name or (f"@{lead.instagram}" if lead.instagram else "your events")
    where = f" in {lead.city}" if lead.city else ""
    return f"I came across {who}{where} and thought Nexivo could make selling tickets for your events a lot easier."


def compose(lead, follow_up=False):
    site = _site()
    signup = f"{site}/auth/register/?ref=scout"
    unsub = f"{site}/scout/u/{lead.unsubscribe_token}/"
    hi = f"Hi {lead.name.split()[0]}" if lead.name and len(lead.name.split()) <= 3 and lead.name[:1].isalpha() else "Hi there"
    if follow_up:
        subject = "Re: selling your tickets on Nexivo"
        body = [f"{hi},",
                "Just following up on my last email in case it got buried. If you have an event coming up, you "
                f"can put it on Nexivo in about 3 minutes and start selling straight away: {signup}",
                "It costs nothing to set up, and we only take 5% when you sell a ticket. If it's not for you, "
                "no worries at all, and I won't email again."]
    else:
        subject = "Sell tickets for your next event with Nexivo"
        body = [f"{hi},", _personal_line(lead),
                "Nexivo is a ticketing platform built for events like yours:",
                "• Your money goes straight to your bank account, usually the next business day. No withdrawal requests.",
                "• We only take 5% per ticket sold (3% from your 3rd event). Free events are completely free.",
                "• Every buyer gets a QR ticket by email, and your team scans them at the gate with a phone.",
                "• Your event page is live in about 3 minutes, with a link you can share anywhere.",
                f"Students at UNIMED and Adeyemi College of Education already buy their tickets on Nexivo. "
                f"You can set up your next event here: {signup}",
                "If you have any questions, just reply to this email."]
    sign = "Nexora\nNexivo Team\n" + site
    footer = f"Don't want emails like this? {unsub}"
    text = "\n\n".join(body + [sign, footer])
    from django.template.loader import render_to_string
    html = render_to_string("emails/scout_outreach.html", {"paragraphs": body, "unsubscribe_url": unsub,
                                                            "site": site})
    return subject, text, html, unsub


# ── sending ──────────────────────────────────────────────────────────────

def in_send_window(lead, now=None):
    now = (now or timezone.now()).astimezone(ZoneInfo(TZ.get(lead.country, "Africa/Lagos")))
    return now.weekday() < 6 and 9 <= now.hour < 18


def sent_today():
    from scout.models import Lead
    start = timezone.now() - timedelta(hours=24)
    return (Lead.objects.filter(emailed_at__gte=start).count()
            + Lead.objects.filter(followed_up_at__gte=start).count())


def _already_on_nexivo(email):
    from accounts.models import User
    return User.objects.filter(email__iexact=email).exists()


def send_due(max_now=3, sender=None):
    """Send up to max_now emails that are due. Returns a short summary."""
    from scout.models import Lead
    if not getattr(settings, "SCOUT_ENABLED", True):
        return "outreach switched off"
    sender = sender or get_sender()
    if not sender:
        return "no sender set up"
    room = max(0, int(getattr(settings, "SCOUT_DAILY_LIMIT", 30)) - sent_today())
    budget = min(max_now, room)
    if budget <= 0:
        return "daily limit reached"

    now = timezone.now()
    first = list(Lead.objects.filter(status=Lead.Status.NEW).exclude(email="").order_by("-score", "created_at")[:30])
    second = list(Lead.objects.filter(status=Lead.Status.EMAILED, emailed_at__lte=now - FOLLOW_UP_AFTER)
                  .order_by("emailed_at")[:30])
    done = 0
    for lead, follow in [(l, True) for l in second] + [(l, False) for l in first]:
        if done >= budget:
            break
        if not in_send_window(lead, now):
            continue
        if Lead.objects.filter(email__iexact=lead.email, status=Lead.Status.UNSUBSCRIBED).exists():
            Lead.objects.filter(pk=lead.pk).update(status=Lead.Status.UNSUBSCRIBED)
            continue
        if _already_on_nexivo(lead.email):
            Lead.objects.filter(pk=lead.pk).update(status=Lead.Status.JOINED)
            continue
        # claim it first so two processes can't both email the same person
        claim_from = Lead.Status.EMAILED if follow else Lead.Status.NEW
        claim_to = Lead.Status.FOLLOWED_UP if follow else Lead.Status.EMAILED
        stamp = {"followed_up_at": now} if follow else {"emailed_at": now}
        if not Lead.objects.filter(pk=lead.pk, status=claim_from).update(status=claim_to, **stamp):
            continue
        subject, text, html, unsub = compose(lead, follow_up=follow)
        try:
            ok, err = sender.send(to=lead.email, subject=subject, text=text, html=html, unsubscribe_url=unsub)
        except Exception as exc:
            ok, err = False, str(exc)
        if not ok:
            Lead.objects.filter(pk=lead.pk).update(status=Lead.Status.BOUNCED if not follow else Lead.Status.EMAILED,
                                                   last_error=err[:300])
            logger.warning("Outreach to %s failed: %s", lead.email, err)
            if "401" in err or "403" in err:
                break          # sender is broken; don't burn through the list
            continue
        done += 1
    return f"sent {done} via {sender.name}"


def sync_replies(sender=None):
    """Mark leads who replied or signed up, so they get no more emails."""
    from accounts.models import User
    from scout.models import Lead
    joined = 0
    active = Lead.objects.filter(status__in=[Lead.Status.NEW, Lead.Status.EMAILED, Lead.Status.FOLLOWED_UP,
                                             Lead.Status.NO_EMAIL, Lead.Status.DMED])
    emails = {e.lower() for e in User.objects.values_list("email", flat=True)}
    for lead in active.exclude(email=""):
        if lead.email.lower() in emails:
            Lead.objects.filter(pk=lead.pk).update(status=Lead.Status.JOINED)
            joined += 1
    replied = 0
    sender = sender or get_sender()
    if sender and sender.name == "gmail":
        for lead in Lead.objects.filter(status__in=[Lead.Status.EMAILED, Lead.Status.FOLLOWED_UP])[:100]:
            try:
                if sender.has_replied(lead.email, lead.emailed_at or lead.created_at):
                    Lead.objects.filter(pk=lead.pk).update(status=Lead.Status.REPLIED, replied_at=timezone.now())
                    replied += 1
            except Exception as exc:
                logger.warning("Reply check failed: %s", exc)
                break
    return f"joined {joined}, replied {replied}"
