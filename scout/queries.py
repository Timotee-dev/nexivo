"""
The searches the finder runs. Every combination below becomes one search;
the finder works through them oldest-first, so over a few weeks it covers
every city, campus and kind of event, then starts again for new events.

To aim it somewhere new, add a city, a school or an event type here.
"""
import itertools
import random

YEAR = "2027"

CITIES = [
    ("Lagos", "NG"), ("Abuja", "NG"), ("Ibadan", "NG"), ("Port Harcourt", "NG"), ("Benin City", "NG"),
    ("Enugu", "NG"), ("Akure", "NG"), ("Ondo", "NG"), ("Ile-Ife", "NG"), ("Osogbo", "NG"), ("Abeokuta", "NG"),
    ("Ilorin", "NG"), ("Owerri", "NG"), ("Uyo", "NG"), ("Calabar", "NG"), ("Kaduna", "NG"), ("Jos", "NG"),
    ("Warri", "NG"), ("Asaba", "NG"), ("Ado-Ekiti", "NG"), ("Awka", "NG"), ("Kano", "NG"), ("Nsukka", "NG"),
    ("Accra", "GH"), ("Kumasi", "GH"), ("Nairobi", "KE"), ("Kigali", "RW"), ("Johannesburg", "ZA"),
    ("London", "GB"), ("Manchester", "GB"), ("Houston", "US"), ("Toronto", "CA"),
]

EVENTS = ["party", "concert", "rave", "comedy show", "beach party", "pool party", "owambe", "hangout",
          "night party", "brunch", "game night", "talent show", "festival", "conference", "summit",
          "fashion show", "movie night", "paint and sip", "karaoke night", "afrobeats party"]

CAMPUSES = [
    "UNILAG", "University of Ibadan", "OAU Ile-Ife", "UNIBEN", "UNN Nsukka", "FUTA", "UNIMED Ondo",
    "Adeyemi College of Education", "AAUA Akungba", "EKSU", "LASU", "Covenant University", "Babcock University",
    "UNILORIN", "UNIPORT", "UI", "FUNAAB", "LAUTECH", "ABU Zaria", "UNIABUJA", "Redeemer's University",
    "Bowen University", "Afe Babalola University", "UNIOSUN", "Yabatech", "Federal Polytechnic Ilaro",
    "Rufus Giwa Polytechnic", "UNIZIK", "FUTO", "UNICAL", "UNIUYO", "DELSU", "KWASU", "Kings University",
]
CAMPUS_EVENTS = ["SUG week", "faculty week", "departmental dinner", "freshers party", "dinner and awards night",
                 "end of semester party", "NACOS week", "health week", "law week", "cultural day", "bonfire night",
                 "pyjamas party", "white party", "send forth", "matriculation party", "valentine party"]

# Other places organisers already sell tickets: they are the easiest to win over.
TICKET_SITES = ["tix.africa", "eventbrite.com", "partyvest.com", "ticketsandmore.com.ng", "nairabox.com",
                "afrotix.com", "egotickets.com", "fixr.co", "allevents.in", "eventbrite.co.uk"]


def _ig(city, event):
    return f'site:instagram.com "{event}" "{city}" tickets {YEAR}'


def all_queries():
    """Yield (query, source, city, country) for every search the finder knows."""
    for (city, cc), event in itertools.product(CITIES, EVENTS):
        yield _ig(city, event), "instagram", city, cc
        yield f'"{event}" "{city}" {YEAR} tickets organiser contact email', "web", city, cc
    for (city, cc), site in itertools.product(CITIES, TICKET_SITES):
        yield f"site:{site} {city} {YEAR}", "ticket_site", city, cc
    for campus, event in itertools.product(CAMPUSES, CAMPUS_EVENTS):
        yield f'"{campus}" "{event}" {YEAR} tickets', "campus", "", "NG"
        yield f'site:instagram.com "{campus}" "{event}"', "campus", "", "NG"
    for city, cc in CITIES:
        for kind in ["event planner", "event organiser", "concert promoter", "party promoter",
                     "event management company", "lounge events", "club night promoter"]:
            yield f'"{kind}" "{city}" "@gmail.com" OR "@yahoo.com" bookings', "web", city, cc


def next_batch(already_ran, n=8, seed=None):
    """Up to n searches, never-run ones first, then the ones run longest ago."""
    rng = random.Random(seed)
    queries = list(all_queries())
    fresh = [q for q in queries if q[0] not in already_ran]
    rng.shuffle(fresh)
    if len(fresh) >= n:
        return fresh[:n]
    by_age = sorted((q for q in queries if q[0] in already_ran), key=lambda q: already_ran[q[0]])
    return fresh + by_age[: n - len(fresh)]
