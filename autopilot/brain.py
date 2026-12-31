"""
Nexivo's own language engine: no outside AI service, nothing to pay for.

It turns a message into weighted words (TF-IDF), compares it with every
example question in knowledge.py and picks the closest intent. Before that
it cleans the text up: Pidgin and slang are mapped to plain words, endings
are trimmed ("tickets", "ticketing" -> "ticket") and misspellings are
corrected against the words it knows ("tiket" -> "ticket").

It only acts when it is reasonably sure; otherwise the message goes to a
person. It also pulls out the things actions need: an email address and a
booking reference.
"""
import difflib
import math
import re
from collections import Counter
from functools import lru_cache

from autopilot.knowledge import INTENTS

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
REF_RE = re.compile(r"\bNXV-[A-Z0-9]{6,10}\b", re.I)

# Pidgin, slang and common shorthand -> plain words.
NORMALISE = {
    "abeg": "please", "pls": "please", "plz": "please", "wetin": "what", "dey": "is", "don": "has",
    "dem": "they", "una": "you", "wey": "that", "comot": "debited", "drop": "arrive", "no": "not",
    "nor": "not", "never": "not", "didnt": "not", "didn't": "not", "dont": "not", "don't": "not",
    "cant": "cannot", "can't": "cannot", "havent": "not", "haven't": "not", "isnt": "not", "wasnt": "not",
    "u": "you", "ur": "your", "tix": "ticket", "tkt": "ticket", "qr": "qr", "acct": "account",
    "acc": "account", "pword": "password", "pwd": "password", "dm": "message", "pay": "pay",
    "debit": "debited", "deducted": "debited", "charged": "debited", "removed": "debited", "collect": "debited",
    "monie": "money", "cash": "money", "funds": "money", "naira": "money", "settlement": "payout",
    "settled": "paid", "withdrawal": "payout", "withdraw": "payout", "gig": "event", "show": "event",
    "party": "event", "concert": "event", "flyer": "flyer", "recieve": "receive", "recieved": "received",
}

STOP = {"the", "a", "an", "to", "for", "of", "on", "in", "at", "and", "or", "is", "it", "me", "my", "i",
        "you", "your", "we", "our", "this", "that", "please", "be", "am", "are", "was", "with", "so",
        "just", "now", "o", "what", "whats", "how", "do", "does", "can", "will", "would", "should", "s", "any", "some", "there", "they", "people", "oh", "sir", "ma", "bro", "guy", "ehn", "na", "abi", "sha", "biko"}


def _stem(w):
    for suf in ("ings", "ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _raw_tokens(text):
    text = EMAIL_RE.sub(" ", text.lower())
    text = REF_RE.sub(" ", text)
    words = re.findall(r"[a-z']+", text)
    out = []
    for w in words:
        w = NORMALISE.get(w, w).replace("'", "")
        for part in w.split():
            if part and part not in STOP:
                out.append(_stem(part))
    return out


@lru_cache(maxsize=1)
def _model():
    docs, labels = [], []
    for name, spec in INTENTS.items():
        for ex in spec["examples"]:
            docs.append(_features(_raw_tokens(ex)))
            labels.append(name)
    vocab = {t for d in docs for t in d if " " not in t}
    df = Counter(t for d in docs for t in set(d))
    n = len(docs)
    idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
    vectors = [_weigh(d, idf) for d in docs]
    return vectors, labels, idf, sorted(vocab)


def _features(tokens):
    feats = list(tokens)
    feats += [f"{a} {b}" for a, b in zip(tokens, tokens[1:])]
    return feats


def _weigh(feats, idf):
    tf = Counter(feats)
    vec = {t: (1 + math.log(c)) * idf.get(t, 0) for t, c in tf.items() if t in idf}
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {t: v / norm for t, v in vec.items()}


def _correct(tokens, vocab):
    fixed = []
    for t in tokens:
        if t in vocab or len(t) < 4:
            fixed.append(t)
            continue
        close = difflib.get_close_matches(t, vocab, n=1, cutoff=0.8)
        fixed.append(close[0] if close else t)
    return fixed


def understand(text):
    """Return {"intent", "confidence", "email", "ref"} for a message."""
    vectors, labels, idf, vocab = _model()
    tokens = _correct(_raw_tokens(text or ""), vocab)
    q = _weigh(_features(tokens), idf)
    best = {}
    for vec, label in zip(vectors, labels):
        score = sum(w * vec.get(t, 0) for t, w in q.items())
        if score > best.get(label, 0):
            best[label] = score
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
    intent, conf = (ranked[0] if ranked else ("", 0.0))
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    email = EMAIL_RE.search(text or "")
    ref = REF_RE.search(text or "")
    return {
        "intent": intent if conf >= MIN_CONFIDENCE else "",
        "confidence": round(conf, 3),
        "margin": round(conf - runner_up, 3),
        "email": email.group(0).lower() if email else "",
        "ref": ref.group(0).upper() if ref else "",
        "ranked": [(name, round(score, 3)) for name, score in ranked[:3]],
    }


MIN_CONFIDENCE = 0.34

NEGATIVE = re.compile(r"\b(reject|refus|denied|turned away|not let|didn.?t let|sent .* back|stopped)", re.I)


def sounds_negative(text):
    return bool(NEGATIVE.search(text or ""))
