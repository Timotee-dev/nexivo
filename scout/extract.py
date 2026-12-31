"""
Turns a search result into an organiser lead: who they are, how to reach
them, and how promising they look.

Instagram is never logged into or scraped: everything for an Instagram lead
comes from the public search result itself (title, snippet, handle). Other
websites are opened once, politely, to look for a contact email and an
Instagram link.
"""
import logging
import re
from urllib.parse import urljoin, urlparse

import requests

from scout.search import UA

logger = logging.getLogger("nexivo.scout")

EMAIL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9.-]+\.[A-Za-z]{2,10}")
PHONE_RE = re.compile(r"(?:\+?234[\s-]?|0)[789][01]\d[\s-]?\d{3}[\s-]?\d{4}")
IG_HANDLE_RE = re.compile(r"(?<![\w.@])@([A-Za-z0-9_](?:[A-Za-z0-9_.]{1,28}[A-Za-z0-9_])?)")
IG_LINK_RE = re.compile(r"instagram\.com/([A-Za-z0-9_.]{2,30})/?", re.I)

EVENT_WORDS = re.compile(r"\b(ticket|tickets|party|concert|show|event|events|rave|festival|gig|night|dinner|"
                         r"week|hangout|owambe|brunch|summit|conference|launch|tour|live|edition|rsvp)\b", re.I)
YEAR_WORDS = re.compile(r"\b(2026|2027)\b")

SKIP_DOMAINS = {
    "wikipedia.org", "youtube.com", "facebook.com", "x.com", "twitter.com", "tiktok.com", "linkedin.com",
    "pinterest.com", "reddit.com", "nairaland.com", "punchng.com", "vanguardngr.com", "pulse.ng",
    "premiumtimesng.com", "guardian.ng", "thecable.ng", "legit.ng", "bbc.com", "cnn.com", "google.com",
    "apple.com", "spotify.com", "amazon.com", "tripadvisor.com", "yelp.com", "nexivo.com.ng", "threads.net",
}
TICKET_DOMAINS = {"tix.africa", "eventbrite.com", "eventbrite.co.uk", "partyvest.com", "ticketsandmore.com.ng",
                  "nairabox.com", "afrotix.com", "egotickets.com", "fixr.co", "allevents.in"}
IG_NOT_HANDLES = {"p", "reel", "reels", "explore", "stories", "tv", "accounts", "about", "legal", "direct",
                  "popular", "web", "developer"}
JUNK_EMAIL = re.compile(r"(noreply|no-reply|donotreply|example\.|sentry|wixpress|\.png|\.jpg|\.webp|"
                        r"domain\.com|email\.com|yourname|privacy@|abuse@|legal@|dpo@|@sentry|@2x)", re.I)
PLATFORM_EMAIL_DOMAINS = TICKET_DOMAINS | {"instagram.com", "facebook.com", "meta.com", "google.com",
                                           "nexivo.com.ng", "godaddy.com", "wix.com", "squarespace.com"}


def _domain(url):
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _matches(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def good_email(e):
    e = e.strip(".").lower()
    if JUNK_EMAIL.search(e):
        return ""
    dom = e.split("@")[-1]
    if _matches(dom, PLATFORM_EMAIL_DOMAINS):
        return ""
    return e


def _emails(text):
    seen = []
    for e in EMAIL_RE.findall(text or ""):
        e = good_email(e)
        if e and e not in seen:
            seen.append(e)
    return seen


def _phone(text):
    m = PHONE_RE.search(text or "")
    return re.sub(r"[\s-]", "", m.group(0)) if m else ""


def _ig_from_url(url):
    p = urlparse(url)
    if not _matches(_domain(url), {"instagram.com"}):
        return ""
    seg = [s for s in p.path.split("/") if s]
    if seg and seg[0].lower() not in IG_NOT_HANDLES:
        return seg[0].lower()
    return ""


def _ig_from_text(text):
    for h in IG_HANDLE_RE.findall(text or ""):
        h = h.lower().rstrip(".")
        if h not in IG_NOT_HANDLES and not h.isdigit() and "." not in h[-4:]:
            return h
    return ""


def _name_from_title(title):
    t = (title or "").strip()
    m = re.match(r"^(.*?)\s*\(@[\w.]+\)", t)            # "Wave Nation (@wavenation) • Instagram ..."
    if m and m.group(1):
        return m.group(1).strip()[:200]
    t = re.split(r"\s+[|•·–-]\s+|\s+on Instagram", t)[0]
    return t.strip(' "\'')[:200]


def fetch_page(url, max_bytes=400_000):
    """The page's text, or "" if it can't be fetched quickly."""
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=8, stream=True, allow_redirects=True)
        if r.status_code >= 400 or "html" not in r.headers.get("Content-Type", "html"):
            return ""
        body = r.raw.read(max_bytes, decode_content=True)
        return body.decode(r.encoding or "utf-8", errors="replace")
    except Exception as exc:
        logger.info("Couldn't open %s: %s", url, exc)
        return ""


def _contact_link(html, base):
    m = re.search(r'href=["\']([^"\']*(?:contact|about)[^"\']*)["\']', html, re.I)
    return urljoin(base, m.group(1)) if m else ""


def to_lead(result, *, source, city="", country="NG", fetch=True):
    """A dict of lead fields for one search result, or None if it isn't an organiser."""
    url = (result.get("url") or "").split("#")[0]
    title, snippet = result.get("title", ""), result.get("snippet", "")
    host = _domain(url)
    if not url.startswith("http") or _matches(host, SKIP_DOMAINS):
        return None
    text = f"{title}\n{snippet}"
    if not EVENT_WORDS.search(text):
        return None

    is_ig = _matches(host, {"instagram.com"})
    if is_ig:
        source = "campus" if source == "campus" else "instagram"
    elif _matches(host, TICKET_DOMAINS):
        source = "ticket_site"

    lead = {
        "source_url": url[:500], "source": source, "city": city, "country": country,
        "name": _name_from_title(title), "event_hint": title.strip()[:200], "snippet": snippet[:1000],
        "instagram": _ig_from_url(url) or _ig_from_text(text), "email": "", "phone": _phone(text),
        "website": "" if is_ig or _matches(host, TICKET_DOMAINS) else f"{urlparse(url).scheme}://{urlparse(url).netloc}",
    }
    emails = _emails(text)

    if fetch and not is_ig:
        page = fetch_page(url)
        if page:
            emails += [e for e in _emails(page.replace("mailto:", " ")) if e not in emails]
            if not lead["instagram"]:
                m = IG_LINK_RE.search(page)
                if m and m.group(1).lower() not in IG_NOT_HANDLES:
                    lead["instagram"] = m.group(1).lower()
            lead["phone"] = lead["phone"] or _phone(page)
            if not emails and lead["website"]:
                contact = _contact_link(page, url)
                if contact and _domain(contact) == host:
                    emails += _emails(fetch_page(contact).replace("mailto:", " "))

    lead["email"] = emails[0] if emails else ""
    lead["score"] = score(lead, text)
    if not (lead["email"] or lead["instagram"]):
        return None          # no way to reach them
    return lead


def score(lead, text):
    s = 0
    s += 50 if lead["email"] else 0
    s += 20 if lead["instagram"] else 0
    s += 10 if lead["phone"] else 0
    s += 10 if YEAR_WORDS.search(text) else 0
    s += 10 if re.search(r"\bticket", text, re.I) else 0
    s += 5 if lead["source"] in ("ticket_site", "campus") else 0
    return min(s, 100)
