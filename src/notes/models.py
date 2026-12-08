from django.conf import settings
from django.db import models


class Note(models.Model):
    id = models.CharField(max_length=12, primary_key=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.TextField()
    created = models.FloatField()
    source = models.TextField()
    info = models.JSONField(default=dict)

    def __str__(self):
        return self.name

    def metadata(self):
        return {"id": self.id, "name": self.name, "created": self.created, "source": self.source, "info": self.info}


class UserSettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    data = models.JSONField(default=dict)

    def __str__(self):
        return f"Settings for user {self.user_id}"
