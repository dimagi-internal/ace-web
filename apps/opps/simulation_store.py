"""First-class simulation storage: Postgres rows + object storage for captures.

Spec: docs/specs/2026-12-09-simulation-first-class-storage.md

Why. Reading a simulation from Drive took ~15 s cold (one Drive listing per
step folder plus one read per YAML) and every capture was proxied from Drive
at 0.6-1.2 s each. Now a view is three indexed queries, and captures are
fetched by the browser straight from object storage, content addressed, with
a one-year immutable cache header.

Drive stays where ACE authors a simulation (``simulation-capture`` writes the
folder); ``sync_from_drive`` copies it here, and the viewer reads only from
here once a simulation has been synced. A simulation that was never synced
still reads from Drive (``simulations_api`` falls back), so nothing breaks
mid-migration.

Captures: ``build_simulation`` is run with a ``file_url`` that writes an
``asset:<drive file id>`` token; each referenced file is copied once to
object storage under ``<prefix>/<sha256><ext>`` and the token rewritten to
``asset:<key>``. ``resolve_assets`` turns tokens into URLs at read time:
presigned S3 GETs when ``SIMULATION_ASSETS_BUCKET`` is set (the labs media
bucket, which the shared ECS task role may Get/Put under ``media/``), else a
members-only ace-web route that serves the bytes from Django storage (dev and
tests).
"""
from __future__ import annotations

import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.core.cache import cache
from django.db import transaction

from . import simulations as sims

log = logging.getLogger(__name__)

TOKEN = "asset:"
IMMUTABLE = "public, max-age=31536000, immutable"
#: A presigned URL is cached so a reload asks the browser for the SAME url (and
#: hits its cache); kept well inside the task role credentials' life.
URL_CACHE_SECONDS = 10 * 60
URL_EXPIRES_SECONDS = 60 * 60
_SYNC_WORKERS = 8
_SAME_ORIGIN_EXTS = (".json", ".yaml", ".yml")


# --- object storage --------------------------------------------------------


class S3AssetStore:
    def __init__(self, bucket: str, region: str | None = None):
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self._s3 = boto3.client("s3", region_name=region,
                                config=Config(signature_version="s3v4"))

    def put(self, key: str, body: bytes, content_type: str) -> None:
        self._s3.put_object(Bucket=self.bucket, Key=key, Body=body,
                            ContentType=content_type, CacheControl=IMMUTABLE)

    def get(self, key: str) -> bytes:
        return self._s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def url(self, key: str) -> str | None:
        cache_key = f"simasset-url:{key}"
        url = cache.get(cache_key)
        if url is None:
            url = self._s3.generate_presigned_url(
                "get_object", Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=URL_EXPIRES_SECONDS)
            cache.set(cache_key, url, URL_CACHE_SECONDS)
        return url


class DjangoStorageAssetStore:
    """Dev/test store: Django's default storage, served by ace-web itself."""

    def __init__(self):
        from django.core.files.storage import default_storage

        self._storage = default_storage

    def put(self, key: str, body: bytes, content_type: str) -> None:
        from django.core.files.base import ContentFile

        if not self._storage.exists(key):
            self._storage.save(key, ContentFile(body))

    def get(self, key: str) -> bytes:
        with self._storage.open(key, "rb") as fh:
            return fh.read()

    def url(self, key: str) -> str | None:
        return None  # the caller falls back to the ace-web asset route


def get_store():
    bucket = getattr(settings, "SIMULATION_ASSETS_BUCKET", "") or ""
    if bucket:
        return S3AssetStore(bucket, getattr(settings, "AWS_REGION", None) or None)
    return DjangoStorageAssetStore()


def _prefix() -> str:
    return (getattr(settings, "SIMULATION_ASSETS_PREFIX", "") or
            "media/ace-web/simulations").strip("/")


# --- sync from Drive ---------------------------------------------------------


def _walk(value, fn):
    """Apply ``fn`` to every string in a JSON-shaped value."""
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_walk(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, fn) for k, v in value.items()}
    return value


def _tokens(value) -> set[str]:
    out: set[str] = set()

    def grab(s: str) -> str:
        if s.startswith(TOKEN):
            out.add(s[len(TOKEN):])
        return s

    _walk(value, grab)
    return out


def _ext(name: str) -> str:
    return name[name.rfind("."):].lower() if "." in name else ""


def _threadsafe_reader(drive):
    """A bytes reader that is safe to call from several threads, or None.

    The real Drive client shares ONE httplib2 transport across calls, and
    concurrent use corrupts responses (drive_client.py § _thread_http);
    only ``get_binary_threadsafe`` carries a per-thread transport. The
    caching wrapper does not proxy it, so look through to the inner client."""
    for candidate in (drive, getattr(drive, "_inner", None)):
        reader = getattr(candidate, "get_binary_threadsafe", None)
        if reader is not None:
            return reader
    return None


def _listed_files(sim_folder) -> dict:
    """{file id: DriveFile} for every file the simulation folder listing saw,
    so syncing needs no per-file metadata call."""
    out = {}
    for _folder, kids in sim_folder.frame_folders:
        for k in kids:
            out[k.id] = k
    return out


def _content_type(name: str, mime: str) -> str:
    return sims._IMAGE_MIME.get(_ext(name)) or mime or "application/octet-stream"


def sync_from_drive(workspace, drive, ace_root_id: str, sim_id: str,
                    opp: str | None = None, store=None):
    """Copy one simulation from Drive into Postgres + object storage.

    Idempotent: a re-sync replaces the rows and uploads only captures it does
    not already hold (same Drive file id and modified time). Returns the
    ``Simulation`` row and a small report."""
    from .models import Simulation, SimulationAsset, SimulationStep

    store = store or get_store()
    folder = sims.find_simulation(drive, ace_root_id, sim_id, opp=opp)
    payload = sims.build_simulation(drive, folder, lambda fid: f"{TOKEN}{fid}")
    wanted = sorted(_tokens(payload))

    existing = Simulation.objects.filter(
        workspace=workspace, opp_slug=folder.opp_slug, sim_id=sim_id).first()
    known: dict[str, SimulationAsset] = {}
    if existing is not None:
        known = {a.drive_file_id: a for a in existing.assets.all() if a.drive_file_id}

    listed = _listed_files(folder)
    reader = _threadsafe_reader(drive)

    def copy_one(fid: str) -> dict:
        meta = listed.get(fid)
        name = getattr(meta, "name", "") or ""
        mod = str(getattr(meta, "modified_time", "") or "")
        prior = known.get(fid)
        if prior is not None and prior.drive_modified and prior.drive_modified == mod:
            return {"fid": fid, "key": prior.key, "name": prior.name,
                    "ctype": prior.content_type, "size": prior.size,
                    "modified": mod, "uploaded": False}
        body = (reader or drive.get_binary)(fid)
        if isinstance(body, str):
            body = body.encode("utf-8")
        ctype = _content_type(name, getattr(meta, "mime_type", ""))
        key = f"{_prefix()}/{hashlib.sha256(body).hexdigest()}{_ext(name)}"
        store.put(key, body, ctype)
        return {"fid": fid, "key": key, "name": name, "ctype": ctype, "size": len(body),
                "modified": mod, "uploaded": True}

    # Fan out only with a per-thread transport; otherwise one at a time.
    with ThreadPoolExecutor(max_workers=_SYNC_WORKERS if reader else 1) as pool:
        copied = list(pool.map(copy_one, wanted))
    key_by_fid = {c["fid"]: c["key"] for c in copied}

    def retoken(s: str) -> str:
        if s.startswith(TOKEN):
            return f"{TOKEN}{key_by_fid.get(s[len(TOKEN):], '')}"
        return s

    payload = _walk(payload, retoken)
    frames = payload.pop("frames", [])
    payload.pop("opp_display_name", None)

    with transaction.atomic():
        sim, _ = Simulation.objects.update_or_create(
            workspace=workspace, opp_slug=folder.opp_slug, sim_id=sim_id,
            defaults={"title": str(payload.get("title") or sim_id)[:300],
                      "payload": payload, "source_folder_id": folder.folder_id,
                      "source_updated_at": str(payload.get("updated_at") or "")})
        sim.steps.all().delete()
        SimulationStep.objects.bulk_create([
            SimulationStep(simulation=sim, index=f["index"], dir=f["dir"][:200],
                           label=str(f.get("label") or "")[:500], day=f.get("day"), data=f)
            for f in frames])
        sim.assets.all().delete()
        rows = [SimulationAsset(
            simulation=sim, key=c["key"], name=c["name"][:300], content_type=c["ctype"],
            size=c["size"], drive_file_id=c["fid"], drive_modified=c["modified"])
            for c in copied]
        SimulationAsset.objects.bulk_create(rows)

    report = {"steps": len(frames), "assets": len({c["key"] for c in copied}),
              "uploaded": sum(1 for c in copied if c["uploaded"]),
              "bytes": sum(c["size"] for c in copied)}
    return sim, report


# --- read --------------------------------------------------------------------


def stored(workspace, sim_id: str, opp: str | None = None):
    from .models import Simulation

    qs = Simulation.objects.filter(workspace=workspace, sim_id=sim_id)
    if opp:
        qs = qs.filter(opp_slug=opp)
    return qs.order_by("-synced_at").first()


def list_stored(workspace, opp: str | None = None) -> list[dict]:
    from .models import Simulation

    qs = Simulation.objects.filter(workspace=workspace)
    if opp:
        qs = qs.filter(opp_slug=opp)
    out = []
    for sim in qs.only("payload", "opp_slug", "sim_id"):
        p = sim.payload or {}
        out.append({k: p.get(k) for k in (
            "id", "opp", "title", "summary", "banner", "period", "surfaces",
            "frame_count", "updated_at")})
    out.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
    return out


def resolve_assets(value, url_for_key):
    """Rewrite ``asset:<key>`` tokens to URLs; an empty key (a capture that
    could not be copied) becomes None rather than a broken link."""
    def fix(s: str):
        if not s.startswith(TOKEN):
            return s
        key = s[len(TOKEN):]
        return url_for_key(key) if key else None

    return _walk(value, fix)


def build_payload(sim, fallback_url) -> dict:
    """The viewer payload for a stored simulation. ``fallback_url(key)`` is the
    ace-web asset route, used when the store has no direct URL."""
    store = get_store()

    def url_for_key(key: str) -> str:
        # Images go straight to object storage (<img> needs no CORS); panel
        # JSON is fetch()ed by the viewer, so it stays same-origin.
        if _ext(key) in _SAME_ORIGIN_EXTS:
            return fallback_url(key)
        return store.url(key) or fallback_url(key)

    payload = dict(sim.payload or {})
    payload["frames"] = [s.data for s in sim.steps.all().order_by("index")]
    return resolve_assets(payload, url_for_key)


def asset_bytes(sim, key: str) -> tuple[bytes, str, str]:
    """(bytes, content type, name) for an asset that belongs to ``sim`` only."""
    asset = sim.assets.filter(key=key).first()
    if asset is None:
        raise sims.SimulationNotFound(key)
    return get_store().get(key), asset.content_type, asset.name
