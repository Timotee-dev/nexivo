"""
Records for Nexivo's autopilot.

AutopilotLog makes every automatic email send-once: a job writes
(kind, key) before it sends, and the unique constraint stops the same
nudge or alert from going out twice, even if two processes race.

SupportConversation keeps each question the assistant answered, so you can
see in the admin what people ask and which ones it passed to you.
"""
from django.db import models


class AutopilotLog(models.Model):
    kind = models.CharField(max_length=40, db_index=True)
    key = models.CharField(max_length=200)
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["kind", "key"], name="autopilot_once")]

    def __str__(self):
        return f"{self.kind}: {self.key}"


class SupportConversation(models.Model):
    class Channel(models.TextChoices):
        CHAT = "chat", "Chat"
        CONTACT = "contact", "Contact form"

    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.CHAT)
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="support_conversations")
    name = models.CharField(max_length=120, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    message = models.TextField()
    intent = models.CharField(max_length=40, blank=True, default="")
    confidence = models.FloatField(default=0)
    answer = models.TextField(blank=True, default="")
    action = models.CharField(max_length=200, blank=True, default="")
    escalated = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%d %b %H:%M} · {self.intent or '?'} · {self.message[:50]}"
