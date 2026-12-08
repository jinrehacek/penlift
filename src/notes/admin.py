from django.contrib import admin

from .models import Note


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "id")
    search_fields = ("name", "owner__email", "id")
    readonly_fields = ("id", "owner", "created", "source", "info")
