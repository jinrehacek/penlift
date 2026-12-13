import base64
import binascii
import hmac
import re
import urllib.parse

from django.contrib.auth import get_user_model
from django.http import HttpResponseRedirect, JsonResponse
from django.utils.functional import SimpleLazyObject

IMPLICIT_USER = "penlift"  # the one user that owns everything while accounts are off

# With accounts on, these answer without a login: the login pages and their API, and the files every page loads.
PUBLIC = re.compile(
    r"^/(?:(?:login|signup|verify|reset|privacy)$"
    r"|_allauth/|accounts/|admin/|static/"
    r"|icon\.svg$|icon-(?:192|512|maskable)\.png$|manifest\.webmanifest$|sw\.js$"
    r"|api/account$)"
)
# These paths exist only while accounts are on.
ACCOUNTS_ONLY = re.compile(
    r"^/(?:(?:login|signup|verify|reset|account|api/account/(?:archive|remember|delete))$|_allauth/|accounts/|admin/)"
)
TOKENS = re.compile(r"^/api/account/tokens(?:/\d+/revoke)?$")  # accounts only as well
# The only paths an agent token opens (accounts on). Everything else needs a login, so a token can't download the
# whole library, change a note or reach the admin.
AGENT = re.compile(r"^/api/agent/")


def accounts_on(request):
    return bool(request.META.get("penlift.accounts"))


def no_store(get_response):
    """Notes change under the same URLs, so nothing is cached unless a view says otherwise."""

    def middleware(request):
        response = get_response(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    return middleware


def basic_auth(get_response):
    """The LAN password: HTTP Basic auth with any user name, when the server was started with one."""

    def authorized(request, password):
        h = request.headers.get("Authorization", "")
        if not h.startswith("Basic "):
            return False
        try:
            _, _, given = base64.b64decode(h[6:], validate=True).decode().partition(":")
        except (binascii.Error, UnicodeDecodeError):
            return False
        return hmac.compare_digest(given.encode(), password.encode())

    def middleware(request):
        password = request.META.get("penlift.password")
        if password and not accounts_on(request) and not authorized(request, password):
            return JsonResponse({}, status=401, headers={"WWW-Authenticate": 'Basic realm="penlift"'})
        return get_response(request)

    return middleware


def require_user(get_response):
    """Accounts on: everything but the login pages needs a logged-in user. Off: the implicit user is logged in."""

    def middleware(request):
        if not accounts_on(request):
            if ACCOUNTS_ONLY.match(request.path_info) or TOKENS.match(request.path_info):
                return JsonResponse({}, status=404)
            username = request.META.get("penlift.test_username", IMPLICIT_USER)
            request.user = SimpleLazyObject(lambda: get_user_model().objects.get(username=username))
            return get_response(request)
        auth = request.headers.get("Authorization", "")
        if AGENT.match(request.path_info) and auth.startswith("Bearer "):
            from .models import AgentToken

            user = AgentToken.user_for(auth[7:].strip())
            if user is None:
                return JsonResponse({"error": "unknown or revoked token"}, status=401)
            request.user = user
            return get_response(request)
        if request.user.is_authenticated or PUBLIC.match(request.path_info):
            return get_response(request)
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
            return HttpResponseRedirect("/login?" + urllib.parse.urlencode({"next": request.get_full_path()}))
        return JsonResponse({"error": "log in first"}, status=401)

    return middleware
