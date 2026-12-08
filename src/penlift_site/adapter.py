from allauth.account.adapter import DefaultAccountAdapter

from .models import Instance


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return Instance.get().signups_open
