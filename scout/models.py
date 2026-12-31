"""
Event organisers the finder has discovered, and what it has done about each.

A lead is unique by email when it has one, otherwise by Instagram handle,
otherwise by the page it came from, so the same organiser is never
contacted twice however many times they turn up in searches.
"""
import secrets

from django.db import models


def _token():
    return secrets.token_urlsafe(16)


class Lead(models.Model):
    class Source(models.TextChoices):
        INSTAGRAM = "instagram", "Instagram"
        TICKET_SITE = "ticket_site", "Other ticket site"
        CAMPUS = "campus", "Campus / student body"
        WEB = "web", "Website / Google"

    class Status(models.TextChoices):
        NEW = "new", "Found — waiting to email"
        NO_EMAIL = "no_email", "No email — DM on Instagram"
        EMAILED = "emailed", "Emailed"
        FOLLOWED_UP = "followed_up", "Followed up"
        REPLIED = "replied", "Replied"
        JOINED = "joined", "Signed up on Nexivo"
        DMED = "dmed", "DM sent (by you)"
        UNSUBSCRIBED = "unsubscribed", "Asked not to be contacted"
        BOUNCED = "bounced", "Email failed"
        SKIPPED = "skipped", "Skipped"

    name = models.CharField(max_length=200, blank=True, default="")
    email = models.EmailField(blank=True, default="", db_index=True)
    phone = models.CharField(max_length=40, blank=True, default="")
    instagram = models.CharField(max_length=60, blank=True, default="", db_index=True)
    website = models.URLField(max_length=500, blank=True, default="")
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.WEB, db_index=True)
    source_url = models.URLField(max_length=500, unique=True)
    event_hint = models.CharField(max_length=200, blank=True, default="")
    city = models.CharField(max_length=60, blank=True, default="")
    country = models.CharField(max_length=2, default="NG")
    snippet = models.TextField(blank=True, default="")
    query = models.CharField(max_length=300, blank=True, default="")
    score = models.PositiveSmallIntegerField(default=0, db_index=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    followed_up_at = models.DateTimeField(null=True, blank=True)
    replied_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, default="")
    unsubscribe_token = models.CharField(max_length=40, unique=True, default=_token)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "-created_at"]

    def __str__(self):
        return self.name or self.email or (f"@{self.instagram}" if self.instagram else self.source_url)


class SearchRun(models.Model):
    """One search the finder ran, so it rotates through searches instead of repeating them."""
    query = models.CharField(max_length=300, unique=True)
    provider = models.CharField(max_length=20, blank=True, default="")
    results = models.PositiveIntegerField(default=0)
    new_leads = models.PositiveIntegerField(default=0)
    ran_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ["-ran_at"]
