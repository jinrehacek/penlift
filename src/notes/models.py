from django.conf import settings
from django.db import models


class Folder(models.Model):
    """A folder in a user's library. Folders nest; a note or folder without a parent sits at the top level."""

    id = models.CharField(max_length=12, primary_key=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.TextField()
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    created = models.FloatField()
    # one of library.FOLDER_COLORS; empty for the default blue
    color = models.CharField(max_length=12, blank=True, default="")

    def __str__(self):
        return self.name

    def info(self):
        return {
            "id": self.id,
            "name": self.name,
            "parent": self.parent_id,
            "created": self.created,
            "color": self.color,
        }


class Note(models.Model):
    id = models.CharField(max_length=12, primary_key=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.TextField()
    created = models.FloatField()
    source = models.TextField()
    info = models.JSONField(default=dict)
    # the database alone knows folders: meta.json stays as it was, so adoption never meets a missing folder
    folder = models.ForeignKey(Folder, null=True, blank=True, on_delete=models.SET_NULL, related_name="notes")

    def __str__(self):
        return self.name

    def metadata(self):
        return {"id": self.id, "name": self.name, "created": self.created, "source": self.source, "info": self.info}


class UserSettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    data = models.JSONField(default=dict)

    def __str__(self):
        return f"Settings for user {self.user_id}"
