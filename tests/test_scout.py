"""Organiser finder: searching, reading results, emailing, stopping."""
import datetime
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from scout import extract, finder, outreach, queries
from scout.models import Lead, SearchRun
from tests.test_events import auth_client

IG_RESULT = {"title": "Wave Nation (@wavenation_ng) • Instagram photos and videos",
             "url": "https://www.instagram.com/wavenation_ng/",
             "snippet": "Lagos biggest beach party 🌊 Tickets out now for Wave Fest 2027. Bookings: wavenationevents@gmail.com"}
IG_POST = {"title": "Instagram", "url": "https://www.instagram.com/p/Cx123/",
           "snippet": "FUTA SUG WEEK 2027 dinner night 🎉 tickets via @futa_sug_official DM for tables"}
WEB_RESULT = {"title": "Owambe Kings | Event planners in Abuja", "url": "https://owambekings.com/events",
              "snippet": "We plan weddings, parties and concerts in Abuja."}
NEWS = {"title": "Big party in Lagos", "url": "https://punchng.com/party", "snippet": "tickets party 2027"}


def lead(**kw):
    d = dict(name="Wave Nation", email="wave@gmail.com", source_url=f"https://x.test/{kw.get('email', 'w')}",
             source="instagram", city="Lagos", country="NG", score=80, event_hint="Wave Fest 2027 tickets")
    d.update(kw)
    return Lead.objects.create(**d)


LAGOS_NOON = datetime.datetime(2027, 1, 6, 12, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=1)))


class QueriesTest(TestCase):
    def test_covers_every_kind_of_source(self):
        sources = {s for _, s, _, _ in queries.all_queries()}
        self.assertEqual(sources, {"instagram", "web", "ticket_site", "campus"})
        self.assertGreater(len(list(queries.all_queries())), 1000)

    def test_runs_new_searches_before_repeating(self):
        allq = [q for q, *_ in queries.all_queries()]
        ran = {q: timezone.now() for q in allq[:-3]}
        batch = [q for q, *_ in queries.next_batch(ran, n=5, seed=1)]
        self.assertEqual(set(batch[:3]), set(allq[-3:]))
        self.assertEqual(len(batch), 5)


class ExtractTest(TestCase):
    def test_instagram_profile(self):
        l = extract.to_lead(IG_RESULT, source="instagram", city="Lagos", fetch=False)
        self.assertEqual((l["instagram"], l["email"], l["name"]), ("wavenation_ng", "wavenationevents@gmail.com", "Wave Nation"))
        self.assertEqual(l["source"], "instagram")
        self.assertGreaterEqual(l["score"], 80)

    def test_instagram_post_takes_handle_from_caption(self):
        l = extract.to_lead(IG_POST, source="campus", fetch=False)
        self.assertEqual((l["instagram"], l["email"], l["source"]), ("futa_sug_official", "", "campus"))

    def test_website_is_opened_for_contact_details(self):
        page = '<a href="mailto:hello@owambekings.com">Email</a> <a href="https://instagram.com/owambekings">IG</a> 08031234567'
        with patch("scout.extract.fetch_page", return_value=page):
            l = extract.to_lead(WEB_RESULT, source="web", city="Abuja")
        self.assertEqual((l["email"], l["instagram"], l["phone"]), ("hello@owambekings.com", "owambekings", "08031234567"))
        self.assertEqual(l["website"], "https://owambekings.com")

    def test_skips_news_unreachable_and_platform_emails(self):
        self.assertIsNone(extract.to_lead(NEWS, source="web", fetch=False))
        self.assertIsNone(extract.to_lead({"title": "Lagos party tickets", "url": "https://x.com/abc", "snippet": ""},
                                          source="web", fetch=False))
        self.assertEqual(extract.good_email("support@tix.africa"), "")
        self.assertEqual(extract.good_email("noreply@party.com"), "")
        self.assertEqual(extract.good_email("logo@2x.png"), "")


class FinderTest(TestCase):
    def test_saves_new_organisers_once(self):
        with patch("scout.search.search", return_value=("duckduckgo", [IG_RESULT, IG_POST, NEWS])), \
             patch("scout.extract.fetch_page", return_value=""):
            finder.run(n_queries=2, pause=0)
            finder.run(n_queries=2, pause=0)
        self.assertEqual(Lead.objects.count(), 2)
        wave = Lead.objects.get(instagram="wavenation_ng")
        self.assertEqual(wave.status, Lead.Status.NEW)
        self.assertEqual(Lead.objects.get(instagram="futa_sug_official").status, Lead.Status.NO_EMAIL)
        self.assertEqual(SearchRun.objects.count(), 4)

    def test_existing_nexivo_user_is_not_a_lead(self):
        User.objects.create_user(email="wavenationevents@gmail.com", password="x", username="w")
        with patch("scout.search.search", return_value=("duckduckgo", [IG_RESULT])):
            finder.run(n_queries=1, pause=0, fetch=False)
        self.assertFalse(Lead.objects.exists())

    def test_stops_when_search_engine_refuses(self):
        with patch("scout.search.search", side_effect=Exception("429")) as s:
            result = finder.run(n_queries=4, pause=0)
        self.assertEqual(s.call_count, 2)
        self.assertIn("2 errors", result)


class FakeSender:
    name = "gmail"

    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def send(self, **kw):
        self.sent.append(kw)
        return (True, "") if self.ok else (False, "gmail 400: bad")

    def has_replied(self, email, since):
        return email == "replied@gmail.com"


class OutreachTest(TestCase):
    def test_sends_personal_email_with_unsubscribe(self):
        l = lead()
        s = FakeSender()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON):
            self.assertEqual(outreach.send_due(sender=s), "sent 1 via gmail")
        m = s.sent[0]
        self.assertEqual(m["to"], "wave@gmail.com")
        self.assertIn("Hi Wave", m["text"])
        self.assertIn("Wave Fest 2027", m["text"])
        self.assertIn("5%", m["text"])
        self.assertIn(f"/scout/u/{l.unsubscribe_token}/", m["text"])
        self.assertIn("Nexora", m["text"])
        self.assertNotIn("founder", m["text"].lower())
        l.refresh_from_db()
        self.assertEqual(l.status, Lead.Status.EMAILED)

    def test_waits_for_working_hours_and_sundays(self):
        lead()
        s = FakeSender()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON.replace(hour=22)):
            outreach.send_due(sender=s)
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON.replace(day=10)):   # Sunday
            outreach.send_due(sender=s)
        self.assertEqual(s.sent, [])

    @override_settings(SCOUT_DAILY_LIMIT=2)
    def test_daily_limit(self):
        for i in range(5):
            lead(email=f"o{i}@gmail.com", source_url=f"https://x.test/{i}")
        s = FakeSender()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON):
            outreach.send_due(max_now=10, sender=s)
            self.assertEqual(outreach.send_due(max_now=10, sender=s), "daily limit reached")
        self.assertEqual(len(s.sent), 2)

    def test_one_follow_up_then_stops(self):
        l = lead(status=Lead.Status.EMAILED, emailed_at=LAGOS_NOON - datetime.timedelta(days=5))
        s = FakeSender()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON):
            outreach.send_due(sender=s)
            outreach.send_due(sender=s)
        self.assertEqual(len(s.sent), 1)
        self.assertIn("following up", s.sent[0]["text"])
        l.refresh_from_db()
        self.assertEqual(l.status, Lead.Status.FOLLOWED_UP)

    def test_never_emails_unsubscribed_or_signed_up(self):
        lead(email="a@gmail.com", source_url="https://x.test/a", status=Lead.Status.UNSUBSCRIBED)
        lead(email="a@gmail.com", source_url="https://x.test/a2")
        lead(email="b@gmail.com", source_url="https://x.test/b")
        User.objects.create_user(email="b@gmail.com", password="x", username="b")
        s = FakeSender()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON):
            outreach.send_due(sender=s)
        self.assertEqual(s.sent, [])
        self.assertEqual(Lead.objects.get(source_url="https://x.test/b").status, Lead.Status.JOINED)

    def test_failed_send_is_recorded(self):
        l = lead()
        with patch("scout.outreach.timezone.now", return_value=LAGOS_NOON):
            outreach.send_due(sender=FakeSender(ok=False))
        l.refresh_from_db()
        self.assertEqual(l.status, Lead.Status.BOUNCED)
        self.assertIn("400", l.last_error)

    def test_nothing_sent_without_a_sender(self):
        lead()
        self.assertEqual(outreach.send_due(), "no sender set up")

    @override_settings(BREVO_API_KEY="xkeysib-main", SCOUT_BREVO_API_KEY="xkeysib-main")
    def test_refuses_to_use_the_ticket_email_account(self):
        self.assertIsNone(outreach.get_sender())

    def test_sync_marks_replies_and_signups(self):
        lead(email="replied@gmail.com", source_url="https://x.test/r", status=Lead.Status.EMAILED,
             emailed_at=timezone.now())
        lead(email="joined@gmail.com", source_url="https://x.test/j", status=Lead.Status.EMAILED,
             emailed_at=timezone.now())
        User.objects.create_user(email="joined@gmail.com", password="x", username="j")
        outreach.sync_replies(sender=FakeSender())
        self.assertEqual(Lead.objects.get(email="replied@gmail.com").status, Lead.Status.REPLIED)
        self.assertEqual(Lead.objects.get(email="joined@gmail.com").status, Lead.Status.JOINED)

    def test_outreach_email_renders(self):
        l = lead()
        subject, text, html, unsub = outreach.compose(l)
        self.assertIn(unsub, html)
        self.assertIn("<p", html)


class PagesTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="boss@t.test", password="x", username="boss",
                                              role=User.Role.SUPER_ADMIN)
        self.cust = User.objects.create_user(email="c@t.test", password="x", username="c")

    def test_only_admin_sees_leads(self):
        lead(instagram="wavenation_ng")
        self.assertEqual(auth_client(self.cust).get("/api/v1/scout/leads/").status_code, 403)
        self.assertEqual(APIClient().get("/api/v1/scout/leads/").status_code, 401)
        d = auth_client(self.admin).get("/api/v1/scout/leads/").json()
        self.assertEqual(d["count"], 1)
        self.assertIn("nexivo.com.ng/auth/register", d["results"][0]["dm_text"])
        self.assertEqual(auth_client(self.admin).get("/api/v1/scout/summary/").json()["total"], 1)

    def test_admin_marks_dm_sent(self):
        l = lead(email="", status=Lead.Status.NO_EMAIL, instagram="x")
        r = auth_client(self.admin).patch(f"/api/v1/scout/leads/{l.id}/", {"status": "dmed"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(auth_client(self.admin).patch(f"/api/v1/scout/leads/{l.id}/", {"status": "emailed"},
                                                       format="json").status_code, 400)
        self.assertEqual(auth_client(self.admin).patch(f"/api/v1/scout/leads/{l.id}/", {"status": "new"},
                                                       format="json").status_code, 400)

    def test_unsubscribe_link(self):
        l = lead()
        lead(email="wave@gmail.com", source_url="https://x.test/other")
        r = self.client.get(f"/scout/u/{l.unsubscribe_token}/")
        self.assertContains(r, "won't hear from us again")
        self.assertEqual(Lead.objects.filter(status=Lead.Status.UNSUBSCRIBED).count(), 2)
        self.assertContains(self.client.get("/scout/u/nope/"), "not recognised")

    def test_search_now_runs_in_the_background(self):
        with patch("scout.jobs.threading.Thread") as t:
            r = auth_client(self.admin).post("/api/v1/scout/run/")
            self.assertIn("Searching now", r.json()["result"])
            r2 = auth_client(self.admin).post("/api/v1/scout/run/")      # first one still "running"
            self.assertIn("already running", r2.json()["result"])
        t.return_value.start.assert_called_once()
        from scout import jobs
        jobs._running.release()

    def test_organisers_page_loads(self):
        self.assertContains(self.client.get("/nexora/organisers/"), "Organiser")


class SearchProvidersTest(TestCase):
    def setUp(self):
        from scout import search
        search._resting.clear()

    def test_duckduckgo_results_are_parsed(self):
        html = ('<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg='
                'https%3A%2F%2Fwww.instagram.com%2Fwavenation_ng%2F&amp;rut=1">Wave Nation (@wavenation_ng)</a>'
                '<a class="result__snippet" href="#">Tickets for <b>Wave Fest</b> 2027</a></div>')
        resp = MagicMock(status_code=200, text=html)
        from scout import search
        with patch("scout.search.requests.post", return_value=resp):
            results = search._duckduckgo("x", 10)
        self.assertEqual(results[0]["url"], "https://www.instagram.com/wavenation_ng/")
        self.assertEqual(results[0]["snippet"], "Tickets for Wave Fest 2027")

    @override_settings(SERPER_API_KEY="k", TAVILY_API_KEY="")
    def test_serper_used_when_key_set(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"organic": [{"title": "t", "link": "https://a.test", "snippet": "s"}]}
        from scout import search
        with patch("scout.search.requests.post", return_value=resp) as p:
            name, results = search.search("q")
        self.assertEqual((name, results[0]["url"]), ("serper", "https://a.test"))
        self.assertEqual(p.call_args.kwargs["headers"]["X-API-KEY"], "k")


class FallbackSearchTest(TestCase):
    def setUp(self):
        from scout import search
        search._resting.clear()

    def test_falls_back_to_bing_when_duckduckgo_is_blocked(self):
        import requests
        from scout import search
        bing_html = ('<ol id="b_results"><li class="b_algo"><h2><a href="https://www.instagram.com/wavenation_ng/">'
                     'Wave Nation (@wavenation_ng)</a></h2><div class="b_caption"><p>Tickets for Wave Fest 2027</p>'
                     '</div></li></ol>')
        ok = MagicMock(status_code=200, text=bing_html)
        with override_settings(TAVILY_API_KEY="", SERPER_API_KEY=""), \
             patch("scout.search.requests.get", return_value=ok):
            name, results = search.search("q")
        self.assertEqual(name, "bing")
        self.assertEqual(results[0]["url"], "https://www.instagram.com/wavenation_ng/")
        self.assertEqual(results[0]["snippet"], "Tickets for Wave Fest 2027")

    @override_settings(TAVILY_API_KEY="tvly-x")
    def test_tavily_first_then_next_engine_on_failure(self):
        import requests
        from scout import search
        good = MagicMock(status_code=200)
        good.json.return_value = {"results": [{"title": "t", "url": "https://a.test", "content": "c"}]}
        with patch("scout.search.requests.post", return_value=good):
            self.assertEqual(search.search("q")[0], "tavily")
        bing = MagicMock(status_code=200, text='<ol id="b_results"></ol>')
        with patch("scout.search.requests.post", side_effect=requests.ConnectTimeout("x")), \
             patch("scout.search.requests.get", return_value=bing):
            name, results = search.search("q2")
        self.assertEqual((name, results), ("bing", []))
        # tavily is now resting, so the next search goes straight to bing
        with patch("scout.search.requests.post") as post, patch("scout.search.requests.get", return_value=bing):
            search.search("q3")
        post.assert_not_called()

    def test_every_engine_failing_raises(self):
        import requests
        from scout import search
        with override_settings(TAVILY_API_KEY="", SERPER_API_KEY=""), \
             patch("scout.search.requests.get", side_effect=requests.ConnectTimeout("x")), \
             patch("scout.search.requests.post", side_effect=requests.ConnectTimeout("x")):
            with self.assertRaises(search.SearchError):
                search.search("q")
