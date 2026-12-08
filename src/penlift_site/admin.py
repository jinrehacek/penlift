from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .models import Instance, Quota


@admin.register(Instance)
class InstanceAdmin(admin.ModelAdmin):
    list_display = ("__str__", "signups_open")

    def has_add_permission(self, request):
        return not Instance.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


class QuotaInline(admin.StackedInline):
    model = Quota
    can_delete = False


class UserWithQuotaAdmin(UserAdmin):
    inlines = (QuotaInline,)
    list_display = ("email", "is_active", "is_staff", "date_joined", "last_login")
    ordering = ("-date_joined",)


User = get_user_model()
admin.site.unregister(User)
admin.site.register(User, UserWithQuotaAdmin)
