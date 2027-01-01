"""
Runs a few searches, turns the results into leads and saves the new ones.

Searches are spaced out and few per run, so free search engines don't block
the site and Render's free server isn't kept busy.
"""
import logging
import time

from django.db import IntegrityError, transaction
from django.utils import timezone

from scout import extract, queries, search

logger = logging.getLogger("nexivo.scout")


def _is_known(lead):
    from accounts.models import User
    from scout.models import Lead
    q = Lead.objects.filter(source_url=lead["source_url"])
    if q.exists():
        return True
    if lead["email"] and (Lead.objects.filter(email__iexact=lead["email"]).exists()
                          or User.objects.filter(email__iexact=lead["email"]).exists()):
        return True
    if lead["instagram"] and Lead.objects.filter(instagram__iexact=lead["instagram"]).exists():
        return True
    return False


def save_lead(fields, query=""):
    from scout.models import Lead
    if _is_known(fields):
        return None
    status = Lead.Status.NEW if fields["email"] else Lead.Status.NO_EMAIL
    try:
        with transaction.atomic():
            return Lead.objects.create(query=query[:300], status=status, **fields)
    except IntegrityError:
        return None


def run(n_queries=4, pause=3.0, fetch=True):
    from scout.models import SearchRun
    ran = dict(SearchRun.objects.values_list("query", "ran_at"))
    batch = queries.next_batch(ran, n=n_queries)
    total_new, errors, done, used = 0, 0, 0, set()
    for i, (q, source, city, country) in enumerate(batch):
        if i and pause:
            time.sleep(pause)
        try:
            provider, results = search.search(q)
            used.add(provider)
        except Exception as exc:
            errors += 1
            logger.warning("Search failed (%s): %s", q, exc)
            if errors >= 2:
                break          # the search engine is refusing us: try again next run
            continue
        done += 1
        new = 0
        for r in results:
            try:
                fields = extract.to_lead(r, source=source, city=city, country=country, fetch=fetch)
            except Exception as exc:
                logger.info("Couldn't read result %s: %s", r.get("url"), exc)
                continue
            if fields and save_lead(fields, q):
                new += 1
        SearchRun.objects.update_or_create(query=q, defaults={"provider": provider, "results": len(results),
                                                               "new_leads": new, "ran_at": timezone.now()})
        total_new += new
    return f"{done} searches via {', '.join(sorted(used)) or 'none'}, {total_new} new organisers, {errors} errors"
