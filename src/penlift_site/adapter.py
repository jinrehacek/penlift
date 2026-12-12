from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter

from .models import Instance


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return Instance.get().signups_open


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    def pre_social_login(self, request, sociallogin):
        """Google found an existing account by its address. Google has confirmed that address, so mark it confirmed
        here too: otherwise the login stops to email a code. If it wasn't confirmed before, whoever signed up with
        it may not own it, so their password goes first (allauth would wipe it too, but only while unconfirmed)."""
        user = sociallogin.user
        if not user.pk or sociallogin.account.pk:
            return  # a new account, or one already linked to this Google account
        for google_email in (e.email for e in sociallogin.email_addresses if e.verified):
            for address in EmailAddress.objects.filter(user=user, email__iexact=google_email, verified=False):
                if user.has_usable_password():
                    user.set_unusable_password()
                    user.save(update_fields=["password"])
                address.verified = True
                address.save(update_fields=["verified"])
