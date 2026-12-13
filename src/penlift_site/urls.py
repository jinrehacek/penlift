from django.contrib import admin
from django.urls import include, path, re_path

from . import views

NOTE = r"^n/(?P<nid>[A-Za-z0-9_-]+)/"

# The admin signs in through Penlift's own login page, which knows about email verification.
admin.site.login = views.admin_login
admin.site.site_header = admin.site.site_title = "Penlift admin"

urlpatterns = [
    path("", views.index),
    path("icon.svg", views.icon_svg),
    re_path(r"^(?P<name>icon-(192|512|maskable)\.png)$", views.icon_png),
    path("manifest.webmanifest", views.manifest),
    path("sw.js", views.service_worker),
    path("privacy", views.account_page),
    path("login", views.account_page),
    path("signup", views.account_page),
    path("verify", views.account_page),
    path("reset", views.account_page),
    path("account", views.account_page),
    path("settings", views.account_page),
    path("_allauth/", include("allauth.headless.urls")),
    path("accounts/", include("allauth.urls")),  # headless-only: just where Google sends people back
    path("admin/", admin.site.urls),
    path("api/account", views.account),
    path("api/account/archive", views.account_archive),
    path("api/account/remember", views.remember),
    path("api/account/delete", views.delete_account),
    path("api/notes", views.notes),
    path("api/settings", views.settings),
    path("api/upload", views.upload),
    path("api/folders", views.folders),
    path("api/compose", views.compose),
    path("api/account/tokens", views.account_tokens),
    re_path(r"^api/account/tokens/(?P<tid>\d+)/revoke$", views.revoke_token),
    path("api/agent/notes", views.agent_notes),
    path("api/agent/search", views.agent_search),
    re_path(r"^api/agent/notes/(?P<nid>[A-Za-z0-9_-]+)$", views.agent_note),
    re_path(r"^api/agent/notes/(?P<nid>[A-Za-z0-9_-]+)/pages/(?P<n>\d{1,6})\.png$", views.agent_page_png),
    re_path(r"^api/agent/notes/(?P<nid>[A-Za-z0-9_-]+)/pages/(?P<n>\d{1,6})\.txt$", views.agent_page_text),
    re_path(r"^api/folders/(?P<fid>[A-Za-z0-9_-]+)/(?P<action>rename|move|color|delete)$", views.folder_action),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/thumb\.png$", views.thumb),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/rename$", views.rename),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/delete$", views.delete),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/move$", views.move),
    re_path(NOTE + r"$", views.editor),
    re_path(NOTE + r"ink$", views.ink),
    re_path(NOTE + r"ink/outline$", views.ink_outline),
    re_path(NOTE + r"ink/pages$", views.ink_pages),
    re_path(NOTE + r"textbox$", views.textbox),
    re_path(NOTE + r"chapters$", views.chapters),
    re_path(NOTE + r"find$", views.find),
    re_path(NOTE + r"bg\.pdf$", views.background),
    re_path(NOTE + r"view\.pdf$", views.view_pdf),
    re_path(NOTE + r"img/(?P<name>[0-9a-f]{16}\.png)$", views.image),
    re_path(NOTE + r"exports/(?P<name>[^/]+\.pdf)$", views.export_file),
    re_path(NOTE + r"(?P<mode>snap|unsnap)$", views.snap),
    re_path(NOTE + r"snapstroke$", views.snap_stroke),
    re_path(NOTE + r"export$", views.export),
]

handler404 = views.not_found
