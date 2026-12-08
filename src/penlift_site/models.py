from django.conf import settings
from django.db import models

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
