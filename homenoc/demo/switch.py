"""A telnet server that behaves like an SG2008: login, enable, pager, option negotiation, log noise."""

from __future__ import annotations

import socketserver
import threading

PASSWORD = "demo-password"


class FakeSwitch(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, name: str, macs: list[tuple[str, int, str]], *, truncate: bool = False):
        super().__init__(("127.0.0.1", 0), _Session)
        self.name, self.macs, self.truncate = name, macs, truncate
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def reply(self, command: str) -> list[str]:
        if command == "show running-config":
            body = ["!SG2008", "#", "vlan 10", ' name "lan"', "#", "vlan 30", ' name "iot"', "#", "#", "#",
                    f'hostname "{self.name}"', "user name admin privilege admin secret 5 $1$not-a-real-hash", "#",
                    'snmp-server community "not-really-public" read-only "viewDefault"', "#"]
            for n in range(1, 9):
                body += [f"interface gigabitEthernet 1/0/{n}", "  switchport general allowed vlan 10,30 tagged",
                         "  spanning-tree", "#"]
            return body if self.truncate else [*body, "end"]
        if command == "show mac address-table":
            return ["                    MAC Address Table", "-" * 60,
                    "MAC                VLAN    Port     Type            Aging",
                    "---                ----    ----     ----            -----",
                    *(f"{m}  {v:<7} {p}  dynamic         aging" for m, v, p in self.macs),
                    "", f"Total MAC Addresses for this criterion: {len(self.macs)}"]
        return ["Error: Bad command"]


class _Session(socketserver.StreamRequestHandler):
    server: FakeSwitch

    def _line(self) -> str:
        raw = bytearray()
        while not raw.endswith(b"\n"):
            b = self.rfile.read(1)
            if not b:
                raise ConnectionError
            if b == b"\xff":        # the client answering an option request
                self.rfile.read(2)
                continue
            raw += b
        return raw.decode().strip()

    def handle(self) -> None:
        def say(text: str) -> None:
            self.wfile.write(text.encode())
        try:
            self.wfile.write(b"\xff\xfb\x01\xff\xfb\x03\xff\xfd\x18")      # WILL ECHO, WILL SGA, DO TTYPE
            say("\r\n******* User Access Login ********\r\n\r\nUser:")
            user = self._line()
            say(f"{user}\r\nPassword:")
            if self._line() != PASSWORD:
                say("\r\nLogin invalid\r\n\r\nUser:")
                return
            name = self.server.name
            say(f"\r\n\r\n#2026-01-01 00:00:00,[User]/5/Login the CLI by {user} on vty0.\r\n\r\n{name}>")
            prompt = f"{name}>"
            while True:
                cmd = self._line()
                say(f"{cmd}\r\n")
                if cmd == "enable":
                    prompt = f"{name}#"
                elif cmd:
                    lines = self.server.reply(cmd)
                    for i in range(0, len(lines), 20):
                        if i:
                            say("Press any key to continue (Q to quit)")
                            self.rfile.read(1)
                            say("\r" + " " * 38 + "\r")
                        say("\r\n".join(lines[i : i + 20]) + "\r\n")
                say(f"\r\n{prompt}")
        except (ConnectionError, OSError):
            return
