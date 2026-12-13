"""Accounts mode over a real socket: signup with an emailed code, login, per-user notes, quotas and the admin."""

import re
import urllib.parse
import uuid

import pytest
from django.core import mail
from django.core.cache import cache

import serve as server
from test_server import Client, listen, make_pdf  # noqa: F401 (listen is a fixture)

API = "/_allauth/browser/v1"
PASSWORD = "correct horse battery"


@pytest.fixture
def accounts(tmp_path, monkeypatch, listen, settings_override):  # noqa: F811
    monkeypatch.setenv("PENLIFT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("PENLIFT_WORKER_URL", raising=False)
    cache.clear()  # rate limits count per IP, and every test comes from 127.0.0.1
    srv = server.make_server(data=str(tmp_path / "data"), host="127.0.0.1", port=0, accounts=True)
    port = listen(srv)

    def client():
        c = Client(port)
        c.get("/login")  # hands out the CSRF cookie
        return c

    return client


@pytest.fixture
def settings_override():
    server.setup()
    from django.conf import settings

    from penlift_site.models import Instance

    old = settings.MAILERS
    settings.MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
    mail.outbox = []
    Instance.objects.update_or_create(pk=1, defaults={"signups_open": True})
    yield
    settings.MAILERS = old
    Instance.objects.update_or_create(pk=1, defaults={"signups_open": False})


def emailed_code(message):
    match = re.search(r"^([A-Z0-9]{4}-[A-Z0-9]{4})$", message.body, re.M)
    assert match, message.body
    return match.group(1)


def sign_up(c, email=None):
    email = email or f"{uuid.uuid4().hex[:10]}@example.com"
    status, body = c.json("POST", f"{API}/auth/signup", {"email": email, "password": PASSWORD})
    assert status == 401, body  # signed up, not logged in until the email is verified
    assert [f["id"] for f in body["data"]["flows"] if f.get("is_pending")] == ["verify_email"]
    (message,) = [m for m in mail.outbox if email in m.to]
    code = emailed_code(message)
    status, body = c.json("POST", f"{API}/auth/email/verify", {"key": code})
    assert status == 200, body
    assert body["data"]["user"]["email"] == email
    return email


def upload(c, tmp_path, name="Lecture.pdf"):
    pdf = tmp_path / name
    make_pdf(str(pdf), pages=1)
    return c.json("POST", "/api/upload", pdf.read_bytes(), headers={"X-Filename": urllib.parse.quote(name)})


def test_anonymous_requests_need_a_login(accounts):
    c = accounts()
    r = c.get("/", headers={"Accept": "text/html"})
    assert (r.status, r.headers["Location"]) == (302, "/login?next=%2F")
    r = c.get("/settings", headers={"Accept": "text/html"})
    assert (r.status, r.headers["Location"]) == (302, "/login?next=%2Fsettings")
    r = c.get("/n/abcdefabcdef/", headers={"Accept": "text/html"})
    assert r.headers["Location"] == "/login?next=%2Fn%2Fabcdefabcdef%2F"
    for path in (
        "/api/notes",
        "/api/settings",
        "/n/abcdefabcdef/ink",
        "/api/notes/abcdefabcdef/thumb.png",
        "/account",
        "/settings",
    ):
        r = c.get(path)
        assert r.status == 401, path
    for path in ("/api/upload", "/n/abcdefabcdef/ink", "/api/settings", "/n/abcdefabcdef/export"):
        assert c.post(path, b"{}").status == 401, path
    for path in ("/login", "/signup", "/verify", "/reset", "/icon.svg", "/manifest.webmanifest", "/sw.js"):
        assert c.get(path).status == 200, path
    assert c.json("GET", "/api/account") == (200, {"accounts": True, "user": None})


def test_signups_start_closed(accounts):
    from penlift_site.models import Instance

    Instance.objects.filter(pk=1).update(signups_open=False)
    c = accounts()
    status, _ = c.json("POST", f"{API}/auth/signup", {"email": "x@example.com", "password": PASSWORD})
    assert status == 403
    assert mail.outbox == []


def test_each_user_sees_only_their_notes(accounts, tmp_path):
    alice, bob = accounts(), accounts()
    sign_up(alice)
    sign_up(bob)
    status, body = upload(alice, tmp_path)
    assert status == 200, body
    nid = body["id"]
    assert [n["id"] for n in alice.json("GET", "/api/notes")[1]] == [nid]
    assert bob.json("GET", "/api/notes") == (200, [])
    for path in (f"/n/{nid}/", f"/n/{nid}/ink", f"/n/{nid}/chapters", f"/api/notes/{nid}/thumb.png"):
        assert alice.get(path).status == 200, path
        assert bob.get(path).status == 404, path
    assert bob.json("POST", f"/api/notes/{nid}/delete")[0] == 404
    assert bob.json("POST", f"/api/notes/{nid}/rename", {"name": "mine"})[0] == 404

    assert alice.json("POST", "/api/settings", {"favs": [1]}) == (200, {"ok": True})
    assert bob.json("GET", "/api/settings") == (200, {})

    # deleting removes the files at once: there is no trash a user could reach
    assert alice.json("POST", f"/api/notes/{nid}/delete") == (200, {"ok": True})
    assert not (tmp_path / "data" / "notes" / nid).exists()
    assert not (tmp_path / "data" / "trash").exists()


def test_login_logout_and_password(accounts):
    c = accounts()
    email = sign_up(c)
    assert c.request("DELETE", f"{API}/auth/session").status == 401  # logged out
    assert c.get("/api/notes").status == 401
    status, _ = c.json("POST", f"{API}/auth/login", {"email": email, "password": "wrong password"})
    assert status == 400
    status, body = c.json("POST", f"{API}/auth/login", {"email": email, "password": PASSWORD})
    assert status == 200, body
    assert c.json("GET", "/api/notes") == (200, [])
    # "keep me logged in" turns the browser-session cookie into a month-long one
    r = c.post("/api/account/remember", {"remember": True})
    assert r.status == 200
    assert "Max-Age=2592000" in r.headers["Set-Cookie"]
    r = c.post("/api/account/remember", {"remember": False})
    assert "Max-Age" not in r.headers["Set-Cookie"]


def test_password_reset_by_code(accounts):
    c = accounts()
    email = sign_up(c)
    c.request("DELETE", f"{API}/auth/session")
    mail.outbox = []
    assert c.json("POST", f"{API}/auth/password/request", {"email": email})[0] == 401  # code sent, flow pending
    code = emailed_code(mail.outbox[0])
    new = "a different long password"
    status, body = c.json("POST", f"{API}/auth/password/reset", {"key": code, "password": new})
    assert status in (200, 401), body
    c.request("DELETE", f"{API}/auth/session")
    assert c.json("POST", f"{API}/auth/login", {"email": email, "password": new})[0] == 200


def test_quota(accounts, tmp_path):
    from django.contrib.auth import get_user_model

    from penlift_site.models import Quota

    c = accounts()
    email = sign_up(c)
    status, body = upload(c, tmp_path)
    assert status == 200
    status, me = c.json("GET", "/api/account")
    assert me["user"]["email"] == email
    assert 0 < me["usage"] < me["quota"] == 500 * 1024 * 1024

    user = get_user_model().objects.get(email=email)
    Quota.objects.filter(user=user).update(limit=me["usage"] + 100)
    status, body = upload(c, tmp_path, "Second.pdf")
    assert (status, body) == (413, {"error": "not enough storage left: delete some notes first"})
    assert len(c.json("GET", "/api/notes")[1]) == 1
    assert len(list((tmp_path / "data" / "notes").iterdir())) == 1  # the rejected upload left nothing behind

    # saving ink is never refused, even over the quota: that would lose drawing
    nid = c.json("GET", "/api/notes")[1][0]["id"]
    ink = c.json("GET", f"/n/{nid}/ink")[1]["ink"]
    ink["pages"][0]["strokes"].append({"tool": "pen", "color": "#000", "width": 5, "pts": [[1, 2, 0.5]] * 500})
    assert c.json("POST", f"/n/{nid}/ink", ink)[1]["saved"] is True


def test_admin_takes_over_single_user_notes(start_both, tmp_path):
    from django.contrib.auth import get_user_model

    from notes.models import Folder, Note
    from penlift_site.models import Instance

    assert not get_user_model().objects.filter(is_superuser=True).exists(), "only this test creates admins"
    data = str(tmp_path / "data")
    off = start_both(data, accounts=False)
    status, body = upload(off, tmp_path)
    assert status == 200
    nid = body["id"]
    assert off.json("POST", "/api/settings", {"pens": "mine"}) == (200, {"ok": True})
    folder = off.json("POST", "/api/folders", {"name": "Term 1"})[1]["id"]
    assert off.json("POST", f"/api/notes/{nid}/move", {"folder": folder}) == (200, {"ok": True})

    # accounts on before there is an admin: the notes wait, and nobody can open them
    start_both(data, accounts=True)
    assert Note.objects.get(pk=nid).owner.username == "penlift"

    admin = server.create_admin("Admin@Example.com", PASSWORD)
    try:
        c = start_both(data, accounts=True)
        assert Note.objects.get(pk=nid).owner == admin
        status, body = c.json("POST", f"{API}/auth/login", {"email": "admin@example.com", "password": PASSWORD})
        assert status == 200, body
        assert [(n["id"], n["folder"]) for n in c.json("GET", "/api/notes")[1]] == [(nid, folder)]
        assert [f["id"] for f in c.json("GET", "/api/folders")[1]] == [folder]  # the folders come along
        assert c.json("GET", "/api/settings") == (200, {"pens": "mine"})
        assert c.json("GET", "/api/account")[1]["user"] == {
            "email": "admin@example.com",
            "admin": True,
            "password": True,
            "providers": [],
        }
        assert c.get("/admin/").status == 200
        with pytest.raises(ValueError):
            server.create_admin("admin@example.com", PASSWORD)

        # a user deleted in the admin leaves note folders behind; they must not become the admin's
        Instance.objects.filter(pk=1).update(signups_open=True)
        bob = Client(c.port)
        bob.get("/login")
        bob_email = sign_up(bob)
        status, body = upload(bob, tmp_path, "Bob.pdf")
        assert status == 200
        bobs = body["id"]
        get_user_model().objects.filter(email=bob_email).delete()
        c = start_both(data, accounts=True)
        c.json("POST", f"{API}/auth/login", {"email": "admin@example.com", "password": PASSWORD})
        assert [n["id"] for n in c.json("GET", "/api/notes")[1]] == [nid]
        assert not Note.objects.filter(pk=bobs).exists()
        assert (tmp_path / "data" / "orphans" / bobs).is_dir()
        assert not (tmp_path / "data" / "notes" / bobs).exists()
    finally:
        Note.objects.filter(owner=admin).delete()
        Folder.objects.filter(owner=admin).delete()
        admin.delete()
        Instance.objects.filter(pk=1).update(notes_adopted=False)


def test_agent_tokens_read_notes_and_nothing_else(accounts, tmp_path):
    from test_server import Client

    alice, bob = accounts(), accounts()
    sign_up(alice)
    sign_up(bob)
    nid = upload(alice, tmp_path)[1]["id"]
    theirs = upload(bob, tmp_path)[1]["id"]
    status, made = alice.json("POST", "/api/account/tokens", {"name": "Claude"})
    assert status == 200 and made["name"] == "Claude" and made["token"].startswith("pl_")
    listed = alice.json("GET", "/api/account/tokens")[1]
    assert [t["name"] for t in listed] == ["Claude"] and "token" not in listed[0]  # the key is shown once

    agent = Client(alice.port)  # no session: only the token
    auth = {"Authorization": f"Bearer {made['token']}"}
    status, notes = agent.json("GET", "/api/agent/notes", headers=auth)
    assert status == 200 and [(n["id"], n["name"], n["pages"]) for n in notes] == [(nid, "Lecture", 1)]
    status, note = agent.json("GET", f"/api/agent/notes/{nid}", headers=auth)
    assert (status, note["pages"], note["chapters"][0]["page"]) == (200, 1, 1)
    r = agent.get(f"/api/agent/notes/{nid}/pages/1.png?dpi=72", headers=auth)
    assert (r.status, r.headers["Content-Type"], r.data[:8]) == (200, "image/png", b"\x89PNG\r\n\x1a\n")
    width = int.from_bytes(r.data[16:20], "big")
    assert abs(width - 595) <= 1  # an A4 page at 72 dpi
    r = agent.get(f"/api/agent/notes/{nid}/pages/1.txt", headers=auth)
    assert r.status == 200 and r.data.decode().splitlines()[0].startswith("lorem ipsum dolor")
    assert agent.get(f"/api/agent/notes/{nid}/pages/2.png", headers=auth).status == 404
    status, found = agent.json("GET", "/api/agent/search?q=consectetur", headers=auth)
    assert status == 200 and found["skipped"] == [] and found["searched"] == 1
    assert len(found["hits"]) == 40 and found["hits"][0]["note"] == nid and found["hits"][0]["page"] == 1

    # the token opens nothing else, and nobody else's notes
    for path in ("/api/notes", "/api/account/archive", "/api/account/tokens", f"/n/{nid}/ink", "/admin/"):
        assert agent.get(path, headers=auth).status in (302, 401), path
    assert agent.get(f"/api/agent/notes/{theirs}", headers=auth).status == 404
    assert agent.get(f"/api/agent/notes/{theirs}/pages/1.png", headers=auth).status == 404
    assert agent.request("POST", "/api/agent/notes", b"{}", auth).status != 200
    assert agent.get("/api/agent/notes", headers={"Authorization": "Bearer pl_forged"}).status == 401
    assert agent.get("/api/agent/notes").status == 401

    # revoking ends it
    assert alice.json("POST", f"/api/account/tokens/{made['id']}/revoke") == (200, {"ok": True})
    assert agent.get("/api/agent/notes", headers=auth).status == 401
    assert bob.json("POST", f"/api/account/tokens/{made['id']}/revoke")[0] == 404


def test_admin_uses_the_login_page(accounts):
    c = accounts()
    r = c.get("/admin/")
    assert r.status == 302
    r = c.get(r.headers["Location"])
    assert (r.status, r.headers["Location"]) == (302, "/login?next=%2Fadmin%2F")
    sign_up(c)
    assert c.get("/admin/login/").status == 403  # logged in, but not an admin


def test_deleting_an_account_removes_everything(accounts, tmp_path):
    from allauth.account.models import EmailAddress
    from django.contrib.auth import get_user_model

    from notes.models import Folder, UserSettings

    alice, bob = accounts(), accounts()
    email = sign_up(alice)
    sign_up(bob)
    nid = upload(alice, tmp_path)[1]["id"]
    kept = upload(bob, tmp_path)[1]["id"]
    assert alice.json("POST", "/api/folders", {"name": "Term 1"})[0] == 200
    assert alice.json("POST", "/api/settings", {"favs": [1]}) == (200, {"ok": True})
    assert alice.json("GET", f"/n/{nid}/ink")[0] == 200  # opened: the note has a cache folder now
    caches = tmp_path / "cache" / "notes"
    assert len(list(caches.iterdir())) == 1
    pk = get_user_model().objects.get(email=email).pk

    assert alice.json("POST", "/api/account/delete", {"password": "wrong password"}) == (
        400,
        {"error": "Wrong password."},
    )
    assert (tmp_path / "data" / "notes" / nid).exists()
    assert alice.json("POST", "/api/account/delete", {"password": PASSWORD}) == (200, {"ok": True})

    assert alice.get("/api/notes").status == 401  # logged out
    assert not (tmp_path / "data" / "notes" / nid).exists()
    assert list(caches.iterdir()) == []
    assert not get_user_model().objects.filter(email=email).exists()
    assert not EmailAddress.objects.filter(email=email).exists()
    assert not Folder.objects.filter(owner_id=pk).exists()
    assert not UserSettings.objects.filter(user_id=pk).exists()
    status, _ = accounts().json("POST", f"{API}/auth/login", {"email": email, "password": PASSWORD})
    assert status == 400
    # nobody else loses anything
    assert [n["id"] for n in bob.json("GET", "/api/notes")[1]] == [kept]
    assert (tmp_path / "data" / "notes" / kept).exists()


def test_account_deletion_is_rate_limited(accounts):
    c = accounts()
    sign_up(c)
    for _ in range(5):
        assert c.json("POST", "/api/account/delete", {"password": "guess"})[0] == 400
    assert c.json("POST", "/api/account/delete", {"password": PASSWORD})[0] == 429
    assert c.json("GET", "/api/account")[1]["user"] is not None


def test_the_only_admin_cannot_delete_their_account(accounts):
    c = accounts()
    server.create_admin("first@example.com", PASSWORD)
    assert c.json("POST", f"{API}/auth/login", {"email": "first@example.com", "password": PASSWORD})[0] == 200
    assert c.json("POST", "/api/account/delete", {"password": PASSWORD}) == (
        409,
        {"error": "You are the only admin. Make someone else an admin first."},
    )
    server.create_admin("second@example.com", PASSWORD)
    assert c.json("POST", "/api/account/delete", {"password": PASSWORD}) == (200, {"ok": True})


def test_accounts_off_hides_account_routes(start_both, tmp_path):
    c = start_both(str(tmp_path / "data"), accounts=False)
    assert c.json("GET", "/api/account") == (200, {"accounts": False})
    for path in ("/login", "/signup", "/account", "/admin/", f"{API}/auth/session", "/accounts/google/login/callback/"):
        assert c.get(path).status == 404, path
    assert c.post("/api/account/delete", b"{}").status == 404
    r = c.get("/settings")  # settings belong to the implicit user then
    assert (r.status, r.headers["Content-Type"]) == (200, "text/html; charset=utf-8")
    assert c.get("/api/account/tokens").status == 404  # no tokens: the LAN password covers agents too
    assert c.json("GET", "/api/agent/notes") == (200, [])


@pytest.fixture
def start_both(tmp_path, monkeypatch, listen, settings_override):  # noqa: F811
    monkeypatch.setenv("PENLIFT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("PENLIFT_WORKER_URL", raising=False)
    cache.clear()

    def go(data, accounts):
        srv = server.make_server(data=data, host="127.0.0.1", port=0, accounts=accounts)
        c = Client(listen(srv))
        c.get("/login" if accounts else "/")
        return c

    return go


# ---------------- Continue with Google ----------------
@pytest.fixture
def google(monkeypatch):
    """A Google OAuth client in the settings, and Google's side of the code exchange answered with `who`."""
    from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
    from allauth.socialaccount.providers.oauth2.client import OAuth2Client
    from django.conf import settings

    providers = {**settings.SOCIALACCOUNT_PROVIDERS}
    providers["google"] = {**providers["google"], "APPS": [{"client_id": "test-client", "secret": "test-secret"}]}
    monkeypatch.setattr(settings, "SOCIALACCOUNT_PROVIDERS", providers)
    who = {}
    monkeypatch.setattr(OAuth2Client, "get_access_token", lambda *a, **kw: {"access_token": "a", "id_token": "t"})
    monkeypatch.setattr(GoogleOAuth2Adapter, "_decode_id_token", lambda self, app, token: dict(who))
    return who


def google_login(c, who, email, sub="1001", verified=True):
    """Clicks "Continue with Google", picks the account at Google, and follows Google back to Penlift."""
    body = urllib.parse.urlencode(
        {
            "provider": "google",
            "process": "login",
            "callback_url": "/login?next=%2F&via=google",
            "csrfmiddlewaretoken": c.cookies["csrftoken"],
        }
    )
    r = c.post(
        f"{API}/auth/provider/redirect",
        body.encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status == 302, r.data[:300]
    to_google = urllib.parse.urlsplit(r.headers["Location"])
    query = urllib.parse.parse_qs(to_google.query)
    assert to_google.netloc == "accounts.google.com"
    assert query["redirect_uri"] == [f"http://127.0.0.1:{c.port}/accounts/google/login/callback/"]
    assert set(query["scope"][0].split()) == {"openid", "email"}
    who.clear()
    who.update({"iss": "https://accounts.google.com", "sub": sub, "email": email, "email_verified": verified})
    back = urllib.parse.urlencode({"state": query["state"][0], "code": "from-google"})
    return c.get(f"/accounts/google/login/callback/?{back}")


def test_google_is_offered_only_when_configured(accounts):
    status, body = accounts().json("GET", f"{API}/config")
    assert status == 200 and body["data"]["socialaccount"]["providers"] == []


def test_google_signup_needs_no_code(accounts, google):
    c = accounts()
    status, body = c.json("GET", f"{API}/config")
    assert [p["id"] for p in body["data"]["socialaccount"]["providers"]] == ["google"]
    r = google_login(c, google, "student@gmail.com")
    assert (r.status, r.headers["Location"]) == (302, "/login?next=%2F&via=google")
    _, body = c.json("GET", "/api/account")
    assert body["user"] == {"email": "student@gmail.com", "admin": False, "password": False, "providers": ["google"]}
    assert mail.outbox == []
    # a Google-only account can still set a password, and then log in with it
    status, body = c.json("POST", f"{API}/account/password/change", {"new_password": PASSWORD})
    assert status == 200, body
    other = accounts()
    status, _ = other.json("POST", f"{API}/auth/login", {"email": "student@gmail.com", "password": PASSWORD})
    assert status == 200
    # the next Google login finds the same account
    again = accounts()
    google_login(again, google, "student@gmail.com")
    assert again.json("GET", "/api/account")[1]["user"]["email"] == "student@gmail.com"


def test_google_signup_follows_the_signup_switch(accounts, google):
    from django.contrib.auth import get_user_model

    from penlift_site.models import Instance

    Instance.objects.filter(pk=1).update(signups_open=False)
    c = accounts()
    r = google_login(c, google, "stranger@gmail.com", sub="2002")
    assert r.status == 302
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["Location"]).query)
    assert query["error"] == ["signup_closed"] and query["via"] == ["google"]
    assert not get_user_model().objects.filter(email="stranger@gmail.com").exists()
    assert c.json("GET", "/api/account")[1]["user"] is None


def test_google_logs_into_an_existing_account(accounts, google):
    from django.contrib.auth import get_user_model

    email = sign_up(accounts())
    c = accounts()
    google_login(c, google, email, sub="3003")
    _, body = c.json("GET", "/api/account")
    assert body["user"]["email"] == email and body["user"]["providers"] == ["google"]
    assert body["user"]["password"] is True  # the address was confirmed, so the password stays
    assert get_user_model().objects.filter(email=email).count() == 1


def test_google_wipes_the_password_of_an_unconfirmed_squatter(accounts, google):
    squatter = accounts()
    email = f"{uuid.uuid4().hex[:10]}@gmail.com"
    status, _ = squatter.json("POST", f"{API}/auth/signup", {"email": email, "password": PASSWORD})
    assert status == 401  # waiting for a code that went to the real owner
    owner = accounts()
    google_login(owner, google, email, sub="4004")
    # logged straight in: Google confirmed the address, so no code is waiting
    assert owner.json("GET", "/api/account")[1]["user"]["password"] is False
    status, _ = accounts().json("POST", f"{API}/auth/login", {"email": email, "password": PASSWORD})
    assert status != 200


def test_google_callback_is_public(accounts, google):
    r = accounts().get("/accounts/google/login/callback/?state=forged&code=x", headers={"Accept": "text/html"})
    assert r.status == 302
    assert "error=" in r.headers["Location"] and "next=" not in r.headers["Location"]


def test_google_only_accounts_confirm_deletion_with_their_email(accounts, google):
    from django.contrib.auth import get_user_model

    c = accounts()
    google_login(c, google, "leaving@gmail.com", sub="5005")
    assert c.json("POST", "/api/account/delete", {"email": "someone@gmail.com"}) == (
        400,
        {"error": "That isn't your email address."},
    )
    assert c.json("POST", "/api/account/delete", {"email": " Leaving@gmail.com "}) == (200, {"ok": True})
    assert not get_user_model().objects.filter(email="leaving@gmail.com").exists()
    # the next Google login starts a fresh account
    google_login(c, google, "leaving@gmail.com", sub="5005")
    assert c.json("GET", "/api/account")[1]["user"]["email"] == "leaving@gmail.com"
