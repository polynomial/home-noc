"""TP-Link JetStream switches (SG2008 and relatives) over telnet.

These switches have a Cisco-like CLI and no export API. Python 3.13 removed
telnetlib, and all that is needed is "refuse every option, then expect", so
the client below is a few dozen lines instead of a dependency on expect(1).

Telnet is plaintext. Keep the management address on a VLAN you trust.
"""

from __future__ import annotations

import re
import socket
import time

from homenoc.inventory import Host, normalise_mac
from homenoc.ssh import DeviceError

connect = socket.create_connection     # replaced by the demo

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
PAGER = b"Press any key to continue"
# The prompt is the last thing on the line: "name>" or, after "enable", "name#".
USER_PROMPT = re.compile(rb"[\r\n][\w().-]+>\s*$")
ENABLE_PROMPT = re.compile(rb"[\r\n][\w().-]+#\s*$")


class Switch:
    def __init__(self, host: Host, timeout: float = 15):
        self.host, self.timeout, self.buf, self.raw = host, timeout, b"", b""
        try:
            self.sock = connect((host.host, host.port or 23), timeout=timeout)
        except OSError as e:
            raise DeviceError(f"{host.name} ({host.host}): {e.strerror or e}") from None

    def __enter__(self) -> Switch:
        try:
            self._login()
        except BaseException:
            self.sock.close()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.sock.close()

    def _fail(self, what: str) -> DeviceError:
        return DeviceError(f"{self.host.name} ({self.host.host}): {what}")

    def _strip_telnet(self) -> bytes:
        """Pull the text out of self.raw, answering option requests with a refusal."""
        out, i, d = bytearray(), 0, self.raw
        while i < len(d):
            if d[i] != IAC:
                out.append(d[i])
                i += 1
                continue
            if i + 1 >= len(d):
                break
            cmd = d[i + 1]
            if cmd == IAC:
                out.append(IAC)
                i += 2
            elif cmd in (DO, DONT, WILL, WONT):
                if i + 2 >= len(d):
                    break
                if cmd in (DO, WILL):
                    self.sock.sendall(bytes([IAC, WONT if cmd == DO else DONT, d[i + 2]]))
                i += 3
            elif cmd == SB:
                end = d.find(bytes([IAC, SE]), i)
                if end < 0:
                    break
                i = end + 2
            else:
                i += 2
        self.raw = d[i:]
        return bytes(out)

    def _expect(self, *patterns: re.Pattern) -> tuple[int, bytes]:
        """Read until one pattern matches; page through long output on the way."""
        deadline = time.monotonic() + self.timeout
        while True:
            for n, pattern in enumerate(patterns):
                if pattern.search(self.buf):
                    text, self.buf = self.buf, b""
                    return n, text
            if PAGER in self.buf.rsplit(b"\n", 1)[-1]:
                head, _, _ = self.buf.rpartition(PAGER)
                self.buf = head.rstrip(b" ")
                self.sock.sendall(b" ")
                deadline = time.monotonic() + self.timeout
            self.sock.settimeout(max(0.05, deadline - time.monotonic()))
            try:
                data = self.sock.recv(65536)
            except (TimeoutError, OSError):
                raise self._fail("stopped answering in the middle of a command") from None
            if not data:
                raise self._fail("closed the connection")
            self.raw += data
            self.buf += self._strip_telnet()

    def _login(self) -> None:
        password = self.host.password().encode()
        self._expect(re.compile(rb"User:\s*$"))
        self.sock.sendall((self.host.user or "admin").encode() + b"\r\n")
        self._expect(re.compile(rb"Password:\s*$"))
        self.sock.sendall(password + b"\r\n")
        got, _ = self._expect(USER_PROMPT, ENABLE_PROMPT, re.compile(rb"(User:|Password:)\s*$"))
        if got == 2:
            raise self._fail("login refused")
        if got == 0:
            self.sock.sendall(b"enable\r\n")
            got, _ = self._expect(ENABLE_PROMPT, re.compile(rb"Password:\s*$"))
            if got == 1:
                self.sock.sendall(password + b"\r\n")
                self._expect(ENABLE_PROMPT)

    def command(self, line: str) -> str:
        self.sock.sendall(line.encode() + b"\r\n")
        _, out = self._expect(ENABLE_PROMPT)
        text = out.decode(errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        body = text.split("\n")
        if body and line in body[0]:
            body = body[1:]
        return "\n".join(body[:-1]).strip("\n") + "\n"


def running_config(switch: Host) -> str:
    with Switch(switch) as s:
        return s.command("show running-config")


_MAC_ROW = re.compile(r"^\s*((?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2})\s+(\d+)\s+(\S+)\s+(\w+)", re.I | re.M)


def parse_mac_table(text: str) -> dict[str, tuple[str, int]]:
    """{mac: (port, vlan)}. A MAC seen in several VLANs is on one port, so the last one wins."""
    return {normalise_mac(mac): (port, int(vlan)) for mac, vlan, port, _ in _MAC_ROW.findall(text)}


def mac_table(switch: Host) -> dict[str, tuple[str, int]]:
    with Switch(switch) as s:
        return parse_mac_table(s.command("show mac address-table"))
