import json
import logging
import os
import re
import shutil
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404
from django.views.generic import TemplateView

from .base import AdminViewMixin


logger = logging.getLogger(__name__)

PLATFORMS = {
    "macos": "macOS",
    "windows": "Windows",
    "linux": "Linux",
}
FETCH_TIMEOUT = 120


def _zip_path(platform):
    return Path(settings.DESKTOP_DOWNLOADS_DIR) / f"tomato-client-{platform}.zip"


def _remote_url(platform):
    """Fetch URL for a platform's zip: DESKTOP_DOWNLOADS_URL_<PLATFORM> (e.g. a presigned
    object-storage URL) wins over DESKTOP_DOWNLOADS_BASE_URL/<filename>."""
    per_platform = os.environ.get(f"DESKTOP_DOWNLOADS_URL_{platform.upper()}")
    if per_platform:
        return per_platform
    if settings.DESKTOP_DOWNLOADS_BASE_URL:
        return f"{settings.DESKTOP_DOWNLOADS_BASE_URL.rstrip('/')}/{_zip_path(platform).name}"
    return None


def _ensure_local(platform):
    """Return the local zip path, fetching it from remote storage (e.g. a GitHub release
    or a bucket the prebuilt zips were uploaded to) into the local cache the first time.
    With DESKTOP_DOWNLOADS_TTL set, a cached zip older than the TTL is re-fetched (for
    rolling release tags like preview-build), falling back to the stale copy on failure."""
    path = _zip_path(platform)
    if path.exists():
        ttl = settings.DESKTOP_DOWNLOADS_TTL
        if ttl <= 0 or time.time() - path.stat().st_mtime <= ttl:
            return path
    url = _remote_url(platform)
    if not url:
        return path if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as response, open(tmp, "wb") as f:
            shutil.copyfileobj(response, f)
        tmp.replace(path)
    except Exception:
        logger.exception(f"Failed fetching desktop app build from {url}")
        tmp.unlink(missing_ok=True)
        return path if path.exists() else None
    return path


def _preconfig_arcname(names):
    """Where tomato-preconfig.json belongs inside the packaged app (see client/src/utils.js)."""
    for name in names:
        match = re.match(r"^(.*?\.app/Contents/Resources/)", name)  # macOS
        if match:
            return f"{match.group(1)}tomato-preconfig.json"
    for name in names:
        match = re.match(r"^(.*?/resources/)", name)  # Windows/Linux
        if match:
            return f"{match.group(1)}tomato-preconfig.json"
    return None


class AdminDesktopDownloadsView(AdminViewMixin, TemplateView):
    name = "desktop_downloads"
    title = "Download Desktop App"

    def get_context_data(self, **kwargs):
        return {
            "platforms": [
                {"key": key, "label": label, "available": _zip_path(key).exists() or bool(_remote_url(key))}
                for key, label in PLATFORMS.items()
            ],
            "server_host": self.request.get_host(),
            **super().get_context_data(**kwargs),
        }

    def get(self, request, *args, **kwargs):
        platform = request.GET.get("download")
        if not platform:
            return super().get(request, *args, **kwargs)
        if platform not in PLATFORMS:
            raise Http404

        source = _ensure_local(platform)
        if source is None:
            raise Http404("No build available for this platform on this server")

        # Copy the zip and append a preconfig file so a fresh install prefills this
        # server's address (append avoids recompressing ~100MB of Electron)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip", prefix="tomato-dl-")
        tmp.close()
        shutil.copyfile(source, tmp.name)
        with zipfile.ZipFile(tmp.name, "a", compression=zipfile.ZIP_DEFLATED) as zf:
            arcname = _preconfig_arcname(zf.namelist())
            if arcname:
                zf.writestr(arcname, json.dumps({"host": request.get_host()}))
            else:
                logger.warning(f"Couldn't find resources dir in {source.name}; serving without preconfig")

        handle = open(tmp.name, "rb")
        Path(tmp.name).unlink()  # POSIX: fine to unlink while the response streams it
        return FileResponse(handle, as_attachment=True, filename=source.name)
