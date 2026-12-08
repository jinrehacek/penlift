import base64
import binascii
import hmac

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.utils.functional import SimpleLazyObject

IMPLICIT_USER = "penlift"  # the one user that owns everything while accounts are off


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
        if password and not authorized(request, password):
            return JsonResponse({}, status=401, headers={"WWW-Authenticate": 'Basic realm="penlift"'})
        return get_response(request)

    return middleware


def implicit_user(get_response):
    def middleware(request):
        username = request.META.get("penlift.test_username", IMPLICIT_USER)
        request.user = SimpleLazyObject(lambda: get_user_model().objects.get(username=username))
        return get_response(request)

    return middleware
