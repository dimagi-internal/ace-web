"""Django admin opens only to a staff person signed in through ace-web's own sign-in.

The admin's own login form checks a stored password — a way in that skips the
admission gate and the second factor. So the form is gone: `/admin/login/` sends a
visitor to the sign-in page and back, and the admin lets in only a COMPLETE browser
session — Google, Connect, or a password with its second factor
(`mfa_enforcement.request_needs_second_factor`), never a bearer token or a session
traded for one (`mfa_enforcement.acts_by_token`) — of an active
staff user. (canopy-web: apps/common/admin_access.py.)
"""
from __future__ import annotations

from urllib.parse import urlencode

from django.contrib import admin
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden, HttpResponseRedirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from apps.auth.mfa_enforcement import acts_by_token, request_needs_second_factor


def has_permission(request: HttpRequest) -> bool:
    user = getattr(request, "user", None)
    return (bool(user is not None and user.is_active and user.is_staff)
            and not acts_by_token(request) and not request_needs_second_factor(request))


def login(request: HttpRequest, extra_context=None) -> HttpResponse:
    """Stands in for `AdminSite.login`: never a password form."""
    nxt = request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        nxt = ""
    nxt = nxt or reverse("admin:index")
    if not request.user.is_authenticated:
        return HttpResponseRedirect(f"{reverse('account_login')}?{urlencode({'next': nxt})}")
    if has_permission(request):
        return HttpResponseRedirect(nxt)
    # Signed in, but not staff (or a token): sending them back to sign-in would loop.
    return HttpResponseForbidden("The admin is for staff accounts, signed in in a browser.")


def install(site: admin.AdminSite = admin.site) -> None:
    site.login = login  # type: ignore[method-assign]
    site.has_permission = has_permission  # type: ignore[method-assign]
