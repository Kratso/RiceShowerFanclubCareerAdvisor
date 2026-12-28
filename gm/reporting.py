"""Tester builds: send each finished career's report to the developer (receiver/, a Cloudflare Worker).

`gm.version.TESTER_BUILD` turns this on for the installed app; a checkout never sends. A report is
the career's decision log and its readable report, zipped: what "Export feedback" holds, minus
config.yaml. Captures are never sent, and Windows user names in paths are masked.

There is no outbox: the reports on disk are the queue. Every minute `step()` looks for the newest
finished career that hasn't been sent, so careers from before this version, or played offline, go
out too. Which ones were sent is kept in runs/reporting.json and checked once a day against the
receiver's own list, so losing track of a sent report doesn't send it twice.

Nothing is sent until the panel has shown its notice (GRACE seconds earlier), nor after it is
turned off there or with `reports: {auto_send: false}` in config.yaml. The receiver enforces its
own caps and can stop every install at once (HTTP 410).
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import quote

from .version import REPORT_URL, TESTER_BUILD, VERSION

GRACE = 120                 # after the notice was first shown: time to turn it off
GAP = 60                    # between reports
PER_DAY = 10
TOTAL = 200                 # per install, ever
MAX_BYTES = 1024 * 1024
DAY = 86400
RETRY_MAX = 6 * 3600
FINAL_TURN = 78
SETTLED = 3600              # a turn-78 log without an end screen counts as finished after this long
LOG_FILE = re.compile(r"career-\d+-(\d+)\.json")
USER_DIR = re.compile(rb"(?i)(\bUsers(?:\\+|/+))[^\\/\"\r\n]+")


class Refused(Exception):
    def __init__(self, status: int, retry_after: int = 0):
        super().__init__(f"HTTP {status}")
        self.status, self.retry_after = status, retry_after


def read_pair(log: Path, report: Path, run: str):
    """Shared readiness check for repairs, local exports and automatic uploads."""
    try:
        raw = log.read_bytes()
        d = json.loads(raw)
        md = report.read_bytes()
        title = md.decode("utf-8").strip().split("\n", 1)[0]
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or str(d.get("run_id")) != run or not title:
        return None
    screens = d.get("screens")
    if not isinstance(screens, list) or not screens or not all(isinstance(s, dict) and s for s in screens):
        return None
    turns = d.get("turns", [0, 0])
    if not isinstance(turns, list) or len(turns) != 2 or not all(type(t) is int for t in turns):
        return None
    if d.get("final") is not None and not isinstance(d["final"], dict):
        return None
    # A finish or evolution packet can survive after the career itself was pruned.
    # Keep it available locally, but never export it as a decision log.
    if turns[-1] >= FINAL_TURN or d.get("final"):
        if not any(s.get("kind") == "turn" and type(s.get("turn")) is int
                   and 1 <= turns[0] <= s["turn"] < FINAL_TURN and s["turn"] <= turns[-1]
                   for s in screens):
            return None
    match = re.search(r"\(run (\d+)\)", title)
    if match and match[1] != run:
        return None
    if match:
        rows = md.partition(b"## Turn by turn")[2].splitlines()
        if sum(bool(re.match(rb"^\| \d+ \|", row)) for row in rows) != len(screens):
            return None
    return log, d, raw, md


def endpoint() -> str:
    """Where reports go, or "" when this copy doesn't send. GM_REPORT_URL: testing from a checkout."""
    override = os.environ.get("GM_REPORT_URL", "")
    if override:
        return override.rstrip("/")
    return REPORT_URL.rstrip("/") if TESTER_BUILD and getattr(sys, "frozen", False) else ""


def request(url: str, headers: dict, body: bytes | None = None, timeout: float = 30) -> dict:
    from .update import _tls
    req = urllib.request.Request(url, data=body, headers={"User-Agent": f"gm-advisor/{VERSION}", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_tls()) as r:
            answer = json.loads(r.read(MAX_BYTES))
    except urllib.error.HTTPError as e:
        wait = e.headers.get("Retry-After") or ""
        e.close()
        raise Refused(e.code, int(wait) if wait.isdigit() else 0) from None
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        raise ValueError("unexpected answer")
    return answer


def pack(stem: str, log: bytes, report: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"feedback/{stem}.json", USER_DIR.sub(rb"\1user", log))
        z.writestr(f"report/{stem}.md", USER_DIR.sub(rb"\1user", report))
    return buf.getvalue()


class Reporter:
    """`logs()`: the folder of decision logs. `load(run_id)`: yields (path, log dict, log bytes,
    report bytes) of its complete reports. `busy()`: reports are being written right now."""

    EVERY = 60

    def __init__(self, state: Path, logs, load, busy=lambda: False, allowed=lambda: True,
                 url: str | None = None, clock=time.time, send=request, cleanup=None):
        self.path, self.logs, self.load, self.busy, self.allowed = Path(state), logs, load, busy, allowed
        self.url = endpoint() if url is None else url
        self.clock, self.send = clock, send
        self.cleanup = cleanup
        self._lock = threading.RLock()          # the state; never held during a request
        self._stop = threading.Event()
        self._unfinished: dict[str, float] = {}  # log name -> mtime of careers without an ending
        self.s = self._read()

    # ------------------------------------------------------------ state

    def _read(self) -> dict:
        s = {"install": secrets.token_hex(16), "enabled": True, "tester": "", "seen_at": 0,
             "sent": {}, "skipped": [], "synced_at": 0, "next_at": 0, "fails": 0, "paused": False}
        try:
            old = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return s
        if not isinstance(old, dict):
            return s
        s.update({k: v for k, v in old.items() if k in s and (
            type(v) is type(s[k]) or (type(s[k]) is int and type(v) is float))})
        if not isinstance(old.get("install"), str) or not re.fullmatch(r"[0-9a-f]{32}", old["install"]):
            s.update(install=secrets.token_hex(16), sent={}, synced_at=0)
        s["sent"] = {run: at for run, at in s["sent"].items() if re.fullmatch(r"[0-9]{1,20}", run)
                     and type(at) in (float, int) and 0 <= at < float("inf")}
        return s

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def on(self) -> bool:
        return bool(self.url) and self.allowed() and self.s["enabled"]

    def snapshot(self) -> dict:
        with self._lock:
            return {"available": bool(self.url) and self.allowed(), "enabled": self.s["enabled"],
                    "tester": self.s["tester"], "sent": len(self.s["sent"]), "paused": self.s["paused"]}

    def configure(self, enabled=None, tester=None, seen=False) -> dict:
        with self._lock:
            if isinstance(enabled, bool):
                self.s["enabled"] = enabled
            if isinstance(tester, str):
                self.s["tester"] = re.sub(r"[\x00-\x1f\x7f]", "", tester).strip()[:40]
            if seen and not self.s["seen_at"]:
                self.s["seen_at"] = self.clock()
            self._save()
            return self.snapshot()

    # ------------------------------------------------------------ sending

    def _finished(self, path: Path, log: dict, mtime: float) -> bool:
        if log.get("final"):
            return True
        turns = log.get("turns") or [0, 0]
        if turns[-1] >= FINAL_TURN:                # the end screen may still come
            return self.clock() - mtime > SETTLED
        self._unfinished[path.name] = mtime
        return False

    def next_report(self):
        """(run id, file stem, zip) of the newest finished career not sent yet, or None."""
        found = []
        for p in self.logs().glob("career-*.json"):
            m = LOG_FILE.fullmatch(p.name)
            if not m or m[1] in self.s["sent"] or m[1] in self.s["skipped"]:
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if self._unfinished.get(p.name) != mtime:
                found.append((mtime, p.name, m[1]))
        for mtime, name, run in sorted(found, reverse=True):
            for path, log, raw, md in self.load(run):
                if path.name != name or not self._finished(path, log, mtime):
                    continue
                data = pack(path.stem, raw, md)
                if len(data) <= MAX_BYTES:
                    return run, path.stem, data
                self._skip(run)
        return None

    def _skip(self, run: str) -> None:
        with self._lock:
            if run not in self.s["skipped"]:
                self.s["skipped"].append(run)
            self._save()

    def _headers(self) -> dict:
        return {"X-Install-Id": self.s["install"]}

    def step(self) -> bool:
        """Send one report if one is due. True when it was sent."""
        now = self.clock()
        s = self.s
        if not self.on() or self.busy() or not s["seen_at"] or now - s["seen_at"] < GRACE:
            return False
        sent = self._send_due(now)
        # Also catch up on confirmations from a previous install version or a
        # receiver sync, even when there is nothing to send or a cap was reached.
        if self.cleanup and s["sent"] and self.on() and not self.busy():
            try:
                self.cleanup(set(s["sent"]))
            except (OSError, ValueError) as e:
                print(f"Report cleanup will retry ({type(e).__name__})")
        return sent

    def _send_due(self, now: float) -> bool:
        s = self.s
        if now < s["next_at"] <= now + 2 * DAY:     # further away than that: the PC's clock was wrong
            return False
        if len(s["sent"]) >= TOTAL or sum(t > now - DAY for t in s["sent"].values()) >= PER_DAY:
            return False
        item = self.next_report()
        if item is None:
            return False
        run = item[0]
        try:
            if not 0 <= now - s["synced_at"] < DAY:
                answer = self.send(self.url + "/v1/sent", self._headers())
                runs = answer.get("runs") if isinstance(answer, dict) else None
                if not isinstance(runs, list) or answer.get("ok") is not True or not all(
                        re.fullmatch(r"[0-9]{1,20}", str(r)) for r in runs):
                    raise ValueError("Invalid list of confirmed uploads")
                with self._lock:
                    for r in runs:
                        s["sent"].setdefault(str(r), 0)
                    s["synced_at"] = now
                    self._save()
                if run in s["sent"]:
                    return False                    # the next step picks another one
            if not self.on():                       # turned off meanwhile
                return False
            answer = self.send(self.url + "/v1/reports", {
                **self._headers(), "X-Run-Id": run, "X-App-Version": VERSION,
                "X-Tester": quote(s["tester"]), "Content-Type": "application/zip"}, item[2])
            if not isinstance(answer, dict) or answer.get("ok") is not True:
                raise ValueError("Upload not acknowledged")
        except Refused as e:
            self._failed(now, run, e)
            return False
        except (OSError, ValueError) as e:          # offline, timeout, not the receiver
            self._failed(now, run, e)
            return False
        with self._lock:
            s["sent"][run] = now
            s.update(next_at=now + GAP, fails=0, paused=False)
            self._save()
        print(f"report sent: {item[1]}")
        return True

    def _failed(self, now: float, run: str, e: Exception) -> None:
        status = getattr(e, "status", 0)
        with self._lock:
            s = self.s
            s["fails"] += 1
            s["paused"] = status == 410
            if status == 410:
                wait = DAY
            elif status in (400, 413):              # this report will never be accepted
                self._skip(run)
                wait = GAP
            else:
                wait = max(min(GAP * 2 ** min(s["fails"] - 1, 10), RETRY_MAX),
                           min(getattr(e, "retry_after", 0), DAY))
            s["next_at"] = now + wait
            self._save()
        print(f"report not sent ({type(e).__name__}: {e}); next try in {wait // 60:.0f} min")

    # ------------------------------------------------------------ background thread

    def start(self) -> None:
        if not self.url:
            return

        def loop():
            while not self._stop.wait(self.EVERY):
                try:
                    self.step()
                except Exception as e:              # noqa: BLE001 – must never take the panel down
                    print(f"report sender: {type(e).__name__}: {e}")
        threading.Thread(target=loop, name="report-sender", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
