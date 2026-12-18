"""Drive bytes served on this origin must not run as a document here.

The download, view and simulation-file routes echo a Content-Type that comes
from Drive. An HTML or SVG file opened directly would otherwise run with the
labs origin's cookies. Each response is sandboxed, nosniff'd, and an active
type goes out as an attachment; images and PDFs stay viewable inline.
"""
import pytest
from django.http import HttpResponse
from django.test import Client

from apps.auth.models import User
from apps.common.served_files import harden
from apps.opps import artifact_view


@pytest.fixture
def client(db):
    user = User.objects.create(email="viewer@example.org", display_name="Viewer")
    c = Client()
    c.force_login(user)
    return c


def _download(monkeypatch, mime):
    monkeypatch.setattr(
        "apps.opps.api.download_artifact_bytes",
        lambda ws, slug, aid, run_id=None: (b"<svg/>", mime),
    )


@pytest.mark.parametrize("mime", ["image/svg+xml", "text/html", "application/xhtml+xml"])
def test_download_of_an_active_type_is_a_sandboxed_attachment(client, monkeypatch, mime):
    _download(monkeypatch, mime)
    r = client.get("/api/w/test-workspace/opps/o/artifacts/f/download")
    assert r.status_code == 200
    assert r["Content-Security-Policy"] == "sandbox"
    assert r["X-Content-Type-Options"] == "nosniff"
    assert r["Content-Disposition"].startswith("attachment")


@pytest.mark.parametrize("mime", ["image/png", "text/markdown", "video/mp4"])
def test_download_of_a_passive_type_stays_inline_but_sandboxed(client, monkeypatch, mime):
    _download(monkeypatch, mime)
    r = client.get("/api/w/test-workspace/opps/o/artifacts/f/download")
    assert r["Content-Security-Policy"] == "sandbox"
    assert r["X-Content-Type-Options"] == "nosniff"
    assert "Content-Disposition" not in r


def test_a_pdf_is_not_sandboxed_so_the_browser_can_draw_it(client, monkeypatch):
    _download(monkeypatch, "application/pdf")
    r = client.get("/api/w/test-workspace/opps/o/artifacts/f/download")
    assert "Content-Security-Policy" not in r
    assert "Content-Disposition" not in r
    assert r["X-Content-Type-Options"] == "nosniff"


def test_view_of_an_svg_is_a_sandboxed_attachment(client, monkeypatch):
    monkeypatch.setattr(
        "apps.opps.api.load_artifact_view",
        lambda ws, slug, fid, run_id=None: artifact_view.ArtifactView(
            body=b"<svg/>", content_type="image/svg+xml", name="chart.svg", web_link="",
        ),
    )
    r = client.get("/api/w/test-workspace/opps/o/artifacts/f/view")
    assert r.status_code == 200
    assert r["Content-Type"] == "image/svg+xml"
    assert r["Content-Security-Policy"] == "sandbox"
    assert r["Content-Disposition"] == "attachment; filename*=UTF-8''chart.svg"


def test_simulation_file_is_sandboxed(client, monkeypatch):
    monkeypatch.setattr(
        "apps.opps.simulations_api.load_simulation_file",
        lambda ws, sim_id, file_id, opp=None: (b"<html/>", "text/html", "x.html"),
    )
    r = client.get("/api/w/test-workspace/simulations/s/files/f")
    assert r.status_code == 200
    assert r["Content-Security-Policy"] == "sandbox"
    assert r["Content-Disposition"].startswith("attachment")


def test_harden_reads_the_base_type_ignoring_parameters():
    r = harden(HttpResponse(b"", content_type="Text/HTML; charset=utf-8"))
    assert r["Content-Disposition"] == "attachment"
