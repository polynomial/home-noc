"""A pretend upsd that speaks enough of the Network UPS Tools protocol for the power logger."""

from __future__ import annotations

import random
import socketserver
import threading

ON_LINE = {
    "device.mfr": "Example", "device.model": "UPS 2200", "ups.status": "OL", "battery.charge": "100",
    "battery.runtime": "2880", "battery.voltage": "26.0", "battery.voltage.nominal": "24",
    "input.voltage": "231", "input.voltage.nominal": "230", "input.transfer.low": "170",
    "input.transfer.high": "260", "output.voltage": "231", "ups.load": "8",
    "ups.realpower": "153", "ups.realpower.nominal": "1980",
}


class FakeUpsd(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, *, jitter: bool = False):
        super().__init__(("127.0.0.1", 0), _Session)
        self.vars, self.jitter = dict(ON_LINE), jitter
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]


class _Session(socketserver.StreamRequestHandler):
    server: FakeUpsd

    def handle(self) -> None:
        for line in self.rfile:
            name = line.decode().split()[-1]
            values = dict(self.server.vars)
            if self.server.jitter:
                values["input.voltage"] = str(random.choice((230, 231, 231, 232)))
                values["ups.realpower"] = str(random.randint(148, 162))
            body = "".join(f'VAR {name} {k} "{v}"\n' for k, v in values.items())
            self.wfile.write(f"BEGIN LIST VAR {name}\n{body}END LIST VAR {name}\n".encode())
