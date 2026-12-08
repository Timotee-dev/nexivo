import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone


def ad_rate_per_day() -> Decimal:
    """
    Price of one day of advertising, in naira. Set ADS_RATE_PER_DAY in the
    environment to change it without a code change.
    """
    return Decimal(str(getattr(settings, "ADS_RATE_PER_DAY", 2000)))


class AdCampaign(models.Model):
    """
    A paid advert a business books on the site: one picture, a short piece of
    copy, and a number of days it stays live.

    The flow is deliberate about money and trust:
      PENDING_PAYMENT -> (server-verified payment) -> PENDING_REVIEW
      -> (a human approves) -> APPROVED -> (dates pass) -> EXPIRED

    Nothing is ever shown to the public on the strength of a payment alone;
    an advert is only visible once someone has approved it, because the
    picture and copy are supplied by strangers.
    """

    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Awaiting payment"
        PENDING_REVIEW = "pending_review", "Paid — awaiting review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"

    class Placement(models.TextChoices):
        HOME = "home", "Home page"
        EVENTS = "events", "Event pages"
        BOTH = "both", "Home page and event pages"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    advertiser = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="ad_campaigns",
    )
    business_name = models.CharField(max_length=120)
    contact_email = models.EmailField()
    contact_phone = models.CharField(max_length=30, blank=True)

    image = models.ImageField(upload_to="ads/%Y/%m/", max_length=500)
    headline = models.CharField(max_length=80)
    body = models.CharField(max_length=200, blank=True)
    target_url = models.URLField(blank=True)

    placement = models.CharField(
        max_length=20, choices=Placement.choices, default=Placement.HOME, db_index=True,
    )
    days = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    status = models.CharField(
        max_length=20, choices=Status.choices,
        default=Status.PENDING_PAYMENT, db_index=True,
    )

    payment_reference = models.CharField(max_length=100, unique=True, db_index=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    starts_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)

    impressions = models.PositiveIntegerField(default=0)
    clicks = models.PositiveIntegerField(default=0)

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="reviewed_ads",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=300, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ad_campaigns"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "starts_at", "ends_at"]),
        ]

    def __str__(self):
        return f"{self.business_name} — {self.headline[:40]}"

    @staticmethod
    def price_for(days: int) -> Decimal:
        return ad_rate_per_day() * Decimal(int(days))

    @property
    def is_live(self) -> bool:
        if self.status != self.Status.APPROVED:
            return False
        now = timezone.now()
        if self.starts_at and self.starts_at > now:
            return False
        if self.ends_at and self.ends_at <= now:
            return False
        return True

    def mark_paid(self):
        """Called only after the gateway has been asked, server-side."""
        if self.status != self.Status.PENDING_PAYMENT:
            return
        self.status = self.Status.PENDING_REVIEW
        self.paid_at = timezone.now()
        self.save(update_fields=["status", "paid_at", "updated_at"])

    def approve(self, by=None):
        """Starts the clock now: the advertiser paid for days of visibility,
        so the countdown begins when it actually becomes visible."""
        now = timezone.now()
        self.status = self.Status.APPROVED
        self.starts_at = now
        self.ends_at = now + timedelta(days=self.days)
        self.reviewed_by = by
        self.reviewed_at = now
        self.rejection_reason = ""
        self.save(update_fields=[
            "status", "starts_at", "ends_at",
            "reviewed_by", "reviewed_at", "rejection_reason", "updated_at",
        ])

    def reject(self, by=None, reason=""):
        self.status = self.Status.REJECTED
        self.reviewed_by = by
        self.reviewed_at = timezone.now()
        self.rejection_reason = reason
        self.save(update_fields=[
            "status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at",
        ])
