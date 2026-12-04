"""Update notice and one-click update from the GitHub releases page.

`check()` asks GitHub for the latest release (one unauthenticated request) and returns it when
its tag is newer than gm.version.VERSION. `install()` downloads the release's
GM-Advisor-Setup.exe into a new temp folder, checks it against the SHA-256 digest GitHub
publishes for the upload, and starts it. The setup stops this app, replaces it and starts the
new version (gm/install.py); the user's files are kept.

Only the installed app (a frozen exe) updates itself: from a checkout, the notice links to the
release page. Turn the check off with `updates: {check: false}` in config.yaml.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from .version import VERSION

REPO = "Kratso/RiceShowerFanclubCareerAdvisor"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "GM-Advisor-Setup.exe"
UA = f"gm-advisor/{VERSION} update check"


def parse_version(tag: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (tag or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(tag: str, current: str = VERSION) -> bool:
    a, b = parse_version(tag), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def release_info(rel: dict) -> dict | None:
    """The fields the panel needs from a GitHub release (None for drafts / prereleases)."""
    if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
        return None
    tag = rel.get("tag_name") or ""
    if parse_version(tag) is None:
        return None
    asset = next((a for a in rel.get("assets") or () if a.get("name") == ASSET), None)
    digest = (asset or {}).get("digest") or ""
    return {
        "version": tag.lstrip("v"),
        "tag": tag,
        "name": rel.get("name") or tag,
        "url": rel.get("html_url") or f"https://github.com/{REPO}/releases/tag/{tag}",
        "notes": (rel.get("body") or "")[:2000],
        "published": rel.get("published_at") or "",
        "asset_url": (asset or {}).get("browser_download_url"),
        "size": (asset or {}).get("size") or 0,
        "sha256": digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None,
    }


def _tls() -> ssl.SSLContext:
    """Windows' certificate store plus certifi's bundle: a fresh Windows install may not have
    GitHub's intermediate certificate cached yet, which Python's TLS cannot fetch by itself."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return ctx


def _open(url: str, timeout: float, **headers):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **headers})
    return urllib.request.urlopen(req, timeout=timeout, context=_tls())


def fetch_latest(timeout: float = 10) -> dict | None:
    with _open(API, timeout, Accept="application/vnd.github+json") as r:
        return release_info(json.loads(r.read().decode("utf-8")))


def check(timeout: float = 10) -> dict | None:
    """The latest release when it is newer than this app, else None. Network errors raise."""
    info = fetch_latest(timeout)
    return info if info and newer(info["tag"]) else None


def can_install() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


def download(info: dict, folder: Path | None = None, timeout: float = 60) -> Path:
    """Download the setup into a new folder and verify its SHA-256. Raises on any mismatch."""
    if not info.get("asset_url") or not info.get("sha256"):
        raise ValueError("the release has no installer with a published checksum")
    folder = Path(folder or tempfile.mkdtemp(prefix="gm-advisor-update-"))
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / ASSET
    h = hashlib.sha256()
    with _open(info["asset_url"], timeout) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 16):
            h.update(chunk)
            f.write(chunk)
    if info.get("size") and dest.stat().st_size != info["size"]:
        dest.unlink(missing_ok=True)
        raise ValueError("the download is incomplete")
    if h.hexdigest() != info["sha256"]:
        dest.unlink(missing_ok=True)
        raise ValueError("the download does not match the release's checksum")
    return dest


def run_setup(setup: Path) -> None:
    """Start the setup detached: it stops this app, installs the update and starts it again."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(setup)], cwd=str(setup.parent), close_fds=True, creationflags=flags)
