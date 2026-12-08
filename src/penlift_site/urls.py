from django.urls import path, re_path

from . import views

NOTE = r"^n/(?P<nid>[A-Za-z0-9_-]+)/"

urlpatterns = [
    path("", views.index),
    path("icon.svg", views.icon_svg),
    re_path(r"^(?P<name>icon-(192|512|maskable)\.png)$", views.icon_png),
    path("manifest.webmanifest", views.manifest),
    path("sw.js", views.service_worker),
    path("api/notes", views.notes),
    path("api/settings", views.settings),
    path("api/upload", views.upload),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/thumb\.png$", views.thumb),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/rename$", views.rename),
    re_path(r"^api/notes/(?P<nid>[A-Za-z0-9_-]+)/delete$", views.delete),
    re_path(NOTE + r"$", views.editor),
    re_path(NOTE + r"ink$", views.ink),
    re_path(NOTE + r"textbox$", views.textbox),
    re_path(NOTE + r"chapters$", views.chapters),
    re_path(NOTE + r"bg/(?P<page>[0-9]+)\.png$", views.page_image),
    re_path(NOTE + r"img/(?P<name>[0-9a-f]{16}\.png)$", views.image),
    re_path(NOTE + r"exports/(?P<name>[^/]+\.pdf)$", views.export_file),
    re_path(NOTE + r"(?P<mode>snap|unsnap)$", views.snap),
    re_path(NOTE + r"snapstroke$", views.snap_stroke),
    re_path(NOTE + r"export$", views.export),
]

handler404 = views.not_found
