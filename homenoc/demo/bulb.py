"""A pretend LIFX bulb: answers the LAN protocol on a local UDP port, and fades like a real one."""

from __future__ import annotations

import socketserver
import struct
import threading
import time

from homenoc.lights import lan


class FakeBulb(socketserver.ThreadingUDPServer):
    daemon_threads = True

    def __init__(self, mac: str, label: str = "", *, on: bool = True, bri: float = 0.5, kelvin: int = 3000):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.mac, self.label = mac, label
        self.power, self.start = on, (0.0, 0.0, bri * 65535, float(kelvin))
        self.goal, self.began, self.ms = self.start, 0.0, 0
        self.ignore = 0         # drop this many packets, like bad Wi-Fi
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def colour(self) -> tuple[float, ...]:
        f = 1.0 if not self.ms else min(1.0, (time.monotonic() - self.began) * 1000 / self.ms)
        return tuple(a + (b - a) * f for a, b in zip(self.start, self.goal, strict=True))


class _Handler(socketserver.BaseRequestHandler):
    server: FakeBulb

    def handle(self) -> None:
        data, sock = self.request
        bulb, message = self.server, lan.parse(data)
        if not message:
            return
        if bulb.ignore:
            bulb.ignore -= 1
            return
        kind, source, sequence, _, body = message

        def answer(kind: int, payload: bytes = b"") -> None:
            sock.sendto(lan.packet(bulb.mac, kind, payload, source=source, sequence=sequence), self.client_address)

        if kind == lan.SET_COLOR:
            *colour, ms = struct.unpack_from("<HHHHI", body, 1)
            bulb.start, bulb.goal, bulb.began, bulb.ms = bulb.colour(), tuple(colour), time.monotonic(), ms
        elif kind == lan.SET_POWER:
            bulb.power = struct.unpack_from("<H", body)[0] > 0
        if data[22] & 2:
            answer(lan.ACK)
        if kind == lan.GET_SERVICE:
            answer(lan.STATE_SERVICE, struct.pack("<BI", 1, bulb.port))
        elif kind == lan.GET:
            answer(lan.STATE, struct.pack("<HHHHhH", *map(round, bulb.colour()), 0, 65535 * bulb.power)
                   + bulb.label.encode()[:32].ljust(32, b"\0") + bytes(8))
