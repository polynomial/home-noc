"""Run a command on a device over SSH, with the options that matter for automation."""

from __future__ import annotations

import subprocess
from pathlib import Path

from homenoc.inventory import Host


class DeviceError(Exception):
    """A device could not be reached or refused a command."""


def ssh_argv(host: Host, *command: str) -> list[str]:
    argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            # First contact records the host key; a *changed* key still fails.
            "-o", "StrictHostKeyChecking=accept-new"]
    if host.ssh_key:
        argv += ["-i", str(Path(host.ssh_key).expanduser()), "-o", "IdentitiesOnly=yes"]
    if host.port:
        argv += ["-p", str(host.port)]
    return [*argv, f"{host.user or 'root'}@{host.host}", *command]


def run(host: Host, command: str, *, timeout: float = 60, stdin: str | None = None) -> bytes:
    try:
        p = subprocess.run(ssh_argv(host, command), capture_output=True, timeout=timeout,
                           input=stdin.encode() if stdin is not None else b"")
    except subprocess.TimeoutExpired:
        raise DeviceError(f"{host.name} ({host.host}): no answer within {timeout:.0f}s") from None
    except FileNotFoundError:
        raise DeviceError("ssh is not installed") from None
    if p.returncode != 0:
        why = p.stderr.decode(errors="replace").strip().splitlines()
        raise DeviceError(f"{host.name} ({host.host}): {why[-1] if why else f'exit status {p.returncode}'}")
    return p.stdout
