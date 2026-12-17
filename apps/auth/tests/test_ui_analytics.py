"""/api/auth/me tells the browser where UI analytics go — or that they are off."""

from __future__ import annotations

import pytest


@pytest.fixture
def signed_in(db, client, django_user_model):
    user = django_user_model.objects.create_user(email="someone@example.com")
    client.force_login(user)
    return client, user


@pytest.mark.django_db
def test_me_carries_the_umami_website_when_configured(signed_in, settings):
    client, user = signed_in
    settings.UMAMI_HOST_URL = "https://labs.example.org/umami"
    settings.UMAMI_WEBSITE_ID = "site-1"
    body = client.get("/api/auth/me").json()
    assert body["ui_analytics"] == {
        "host_url": "https://labs.example.org/umami",
        "website_id": "site-1",
    }
    assert body["id"] == user.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("host", "site"),
    [("", ""), ("https://labs.example.org/umami", ""), ("", "site-1")],
)
def test_either_setting_empty_turns_analytics_off(signed_in, settings, host, site):
    client, _ = signed_in
    settings.UMAMI_HOST_URL = host
    settings.UMAMI_WEBSITE_ID = site
    assert client.get("/api/auth/me").json()["ui_analytics"] is None


@pytest.mark.django_db
def test_signed_out_visitor_gets_no_config(client):
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401
    assert "ui_analytics" not in resp.content.decode()
