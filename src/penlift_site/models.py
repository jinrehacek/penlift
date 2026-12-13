import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

DEFAULT_QUOTA = 500 * 1024 * 1024


class Instance(models.Model):
    """Settings for the whole server: one row, edited in the admin."""

    signups_open = models.BooleanField(
        default=False, help_text="Let anyone create an account. Closed by default, so a new server stays private."
    )
    notes_adopted = models.BooleanField(
        default=False,
        editable=False,
        help_text="The first admin has taken over the note folders found on disk. This happens once.",
    )

    class Meta:
        verbose_name = verbose_name_plural = "server settings"

    def __str__(self):
        return "Server settings"

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Quota(models.Model):
    """How much a user may store: uploaded originals plus ink. Page images and exports don't count."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quota")
    limit = models.BigIntegerField(default=DEFAULT_QUOTA, help_text="bytes")

    def __str__(self):
        return f"Quota for user {self.user_id}"

    @classmethod
    def limit_for(cls, user_id):
        return cls.objects.get_or_create(user_id=user_id)[0].limit


class AgentToken(models.Model):
    """A key that lets an agent read its owner's notes through /api/agent/ (see views.py), and nothing else. Only a
    hash is stored: the key itself is shown once, when it's made."""

    PREFIX = "pl_"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_tokens")
    name = models.CharField(max_length=80)
    digest = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    last_used = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} (user {self.user_id})"

    @staticmethod
    def hash(key):
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def make(cls, user, name):
        """A new token; returns it with its key, which exists nowhere else."""
        key = cls.PREFIX + secrets.token_urlsafe(32)
        return cls.objects.create(user=user, name=name.strip()[:80] or "Agent", digest=cls.hash(key)), key

    @classmethod
    def user_for(cls, key):
        """The active user a key belongs to, or None."""
        if not key.startswith(cls.PREFIX):
            return None
        token = cls.objects.select_related("user").filter(digest=cls.hash(key), user__is_active=True).first()
        if token is None:
            return None
        now = timezone.now()
        if token.last_used is None or (now - token.last_used).total_seconds() > 60:  # a write per minute at most
            cls.objects.filter(pk=token.pk).update(last_used=now)
        return token.user

    def info(self):
        return {
            "id": self.pk,
            "name": self.name,
            "created": self.created.isoformat(),
            "last_used": self.last_used.isoformat() if self.last_used else None,
        }
