"""Back up every device's configuration into a git repository.

What makes this more than a loop around scp:

* A backup is only committed when the configuration really changed. The header
  timestamps that differ on every export are removed first, so `git log` on a
  device is a list of changes, not a list of days.
* A truncated export never replaces a good one. Each format has a completeness
  check, and a file that suddenly halves in size is refused until --force.
* One dead device does not stop the others, but it does make the run fail.
* Credentials are taken out of text exports. Backups that cannot be redacted
  (the UniFi .unf holds the whole controller) are kept beside the repository
  history, not in it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from homenoc import ssh
from homenoc.devices import routeros, tplink
from homenoc.inventory import Host, Inventory
from homenoc.redact import redact
from homenoc.ssh import DeviceError

BLOBS = "blobs"          # git-ignored; binary backups that contain secrets
STATUS = "status.json"   # git-ignored; when each device last succeeded
KEEP_BLOBS = 10
SHRINK_LIMIT = 0.5


@dataclass
class Result:
    device: str
    state: str      # changed | unchanged | failed
    detail: str
    path: str | None = None


def clean_routeros(text: str) -> str:
    if not re.search(r"^/(interface|ip)\b", text, re.M):
        raise DeviceError("the export has no /interface or /ip section; refusing to keep it")
    # "# 2026-01-31 02:00:00 by RouterOS 7.20" changes on every run. Older versions
    # write "# jan/31/2026 02:00:00 by RouterOS 7.10".
    return re.sub(r"^# \S+ [\d:]{8} by (RouterOS)", r"# by \1", text, count=1, flags=re.M)


def clean_tplink(text: str) -> str:
    # The switch interleaves its own log lines ("#2026-01-31 02:00:00,[User]/5/...") with output.
    lines = [ln.rstrip() for ln in text.splitlines() if not re.match(r"^#\d{4}-\d\d-\d\d [\d:]{8},", ln)]
    if not any(ln == "end" for ln in lines[-5:]):
        raise DeviceError("the running-config stops before its 'end' line; refusing to keep it")
    # Hundreds of bare "#" separators carry no information and make diffs noisy.
    out: list[str] = []
    for ln in lines:
        if ln in ("", "#") and out and out[-1] in ("", "#"):
            continue
        out.append(ln)
    return "\n".join(out).strip("\n") + "\n"


_UNIFI_FIND = """
for d in /data/autobackup /data/unifi/data/backup/autobackup /usr/lib/unifi/data/backup/autobackup; do
  f=$(ls -1t "$d"/autobackup_*.unf 2>/dev/null | head -1)
  [ -n "$f" ] && { echo "$f"; exit 0; }
done
exit 1
"""


def unifi_autobackup(host: Host) -> tuple[str, bytes]:
    try:
        path = ssh.run(host, "sh -s", stdin=_UNIFI_FIND).decode().strip()
    except DeviceError as e:
        if "exit status 1" in str(e):
            raise DeviceError(f"{host.name}: no autobackup_*.unf found; turn on Auto Backup in the "
                              "controller's settings") from None
        raise
    if not re.fullmatch(r"/[\w./-]+\.unf", path):
        raise DeviceError(f"{host.name}: unexpected backup path {path!r}")
    data = ssh.run(host, f"cat {path}", timeout=300)
    if len(data) < 1024:
        raise DeviceError(f"{host.name}: {path} is only {len(data)} bytes")
    return Path(path).name, data


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class Backup:
    def __init__(self, inv: Inventory, dest: str | None = None, *, force: bool = False):
        self.inv, self.force = inv, force
        self.dir = Path(dest or inv.backup.get("dir", "~/home-noc-backups")).expanduser()
        self.redact = inv.backup.get("redact", True)

    def git(self, *args: str) -> str:
        p = subprocess.run(["git", "-C", str(self.dir), *args], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"git {args[0]}: {p.stderr.strip()}")
        return p.stdout

    def prepare(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not (self.dir / ".git").exists():
            self.git("init", "-q", "-b", "main")
            self.git("config", "user.name", "home-noc")
            self.git("config", "user.email", "home-noc@localhost")
        ignore = self.dir / ".gitignore"
        if not ignore.exists():
            ignore.write_text(f"/{BLOBS}/\n/{STATUS}\n")
            self.git("add", ".gitignore")
            self.git("commit", "-q", "-m", "Start configuration backups")

    def _write_text(self, device: str, filename: str, text: str) -> Result:
        if self.redact:
            text = redact(text)
        rel = Path(_slug(device)) / filename
        path = self.dir / rel
        old = path.read_text() if path.exists() else None
        if old and len(text) < len(old) * SHRINK_LIMIT and not self.force:
            raise DeviceError(f"{rel} would shrink from {len(old)} to {len(text)} bytes; "
                              "use --force if that is right")
        if old == text:
            self.git("add", "--", str(rel))     # in case the last run stopped between writing it and this
            return Result(device, "unchanged", f"{len(text.splitlines())} lines", str(rel))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, path)
        self.git("add", "--", str(rel))
        added, removed = (self.git("diff", "--cached", "--numstat", "--", str(rel)).split() or ["0", "0"])[:2]
        return Result(device, "changed", f"+{added} -{removed} lines", str(rel))

    def _write_blob(self, device: str, filename: str, data: bytes) -> Result:
        folder = self.dir / BLOBS / _slug(device)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / filename
        if path.exists() and path.read_bytes() == data:
            return Result(device, "unchanged", f"{filename}, {len(data) // 1024} KiB", str(path.relative_to(self.dir)))
        tmp = folder / f".{filename}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        kept = sorted((p for p in folder.iterdir() if not p.name.startswith(".")), key=lambda p: p.stat().st_mtime)
        for stale in kept[:-KEEP_BLOBS]:
            stale.unlink()
        return Result(device, "changed", f"{filename}, {len(data) // 1024} KiB (not in git)", str(path.relative_to(self.dir)))

    def _monitor_files(self, host: Host) -> Result:
        files = host.extra.get("backup_files", ["/etc/nixos/configuration.nix"])
        results = []
        for f in files:
            if not re.fullmatch(r"/[\w./-]+", f):
                raise DeviceError(f"{host.name}: backup_files entry {f!r} is not a plain absolute path")
            # On the monitor itself there is no need for an SSH key that can log in to it as root.
            data = Path(f).read_bytes() if os.environ.get("NOC_ON_MONITOR") else ssh.run(host, f"cat {f}")
            results.append(self._write_text(host.name, f.lstrip("/"), data.decode()))
        changed = [r for r in results if r.state == "changed"]
        return Result(host.name, "changed" if changed else "unchanged",
                      f"{len(changed)} of {len(results)} files changed" if changed else f"{len(results)} file(s)",
                      str(Path(_slug(host.name))))

    def jobs(self) -> list[tuple[str, Callable[[], Result]]]:
        inv, jobs = self.inv, []
        if inv.router:
            r = inv.router
            jobs.append((r.name, lambda: self._write_text(r.name, "export.rsc", clean_routeros(routeros.export(r)))))
        for s in inv.switches:
            jobs.append((s.name, lambda s=s: self._write_text(
                s.name, "running-config.txt", clean_tplink(tplink.running_config(s)))))
        if inv.unifi:
            u = inv.unifi
            jobs.append((u.name, lambda: self._write_blob(u.name, *unifi_autobackup(u))))
        if inv.monitor:
            m = inv.monitor
            jobs.append((m.name, lambda: self._monitor_files(m)))
        return jobs

    def run(self, only: list[str] | None = None) -> list[Result]:
        jobs = self.jobs()
        if only:
            unknown = set(only) - {name for name, _ in jobs}
            if unknown:
                raise RuntimeError(f"no backup for {', '.join(sorted(unknown))}; "
                                   f"known devices: {', '.join(name for name, _ in jobs)}")
            jobs = [j for j in jobs if j[0] in only]
        self.prepare()
        results = []
        for name, job in jobs:
            try:
                results.append(job())
            except (DeviceError, OSError, RuntimeError, UnicodeDecodeError) as e:
                results.append(Result(name, "failed", str(e)))
        self._commit(results)
        self._record(results)
        if self.inv.backup.get("push"):     # every run, so a push that failed is retried
            self.git("push", "-q")
        return results

    def _commit(self, results: list[Result]) -> None:
        staged = self.git("diff", "--cached", "--name-only").split("\n")
        names = sorted({r.device for r in results if r.state == "changed" and r.path and not r.path.startswith(BLOBS)})
        if any(staged):
            self.git("commit", "-q", "-m", "Backup: " + (", ".join(names) or "pending changes"))

    def _record(self, results: list[Result]) -> None:
        path = self.dir / STATUS
        status = json.loads(path.read_text()) if path.exists() else {}
        for r in results:
            entry = status.setdefault(r.device, {})
            if r.state != "failed":
                entry.update(last_success=int(time.time()), error=None)
            else:
                entry["error"] = r.detail
        path.write_text(json.dumps(status, indent=1) + "\n")

    def stale(self, max_days: float) -> list[tuple[str, str]]:
        """Devices whose newest good backup is missing or too old."""
        path = self.dir / STATUS
        status = json.loads(path.read_text()) if path.exists() else {}
        found = []
        for name, _ in self.jobs():
            last = status.get(name, {}).get("last_success")
            if last is None:
                found.append((name, "never backed up"))
            elif time.time() - last > max_days * 86400:
                found.append((name, f"last good backup {(time.time() - last) / 86400:.1f} days ago"))
        return found
