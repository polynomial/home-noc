"""The parts of the LIFX LAN protocol the controller needs: UDP to the bulb, no cloud, no account."""

from __future__ import annotations

import random
import socket
import struct
import time
from collections.abc import Iterator

from homenoc.inventory import Host
from homenoc.lights.schedule import Light

PORT = 56700
GET_SERVICE, STATE_SERVICE, ACK, GET, SET_COLOR, STATE, SET_POWER = 2, 3, 45, 101, 102, 107, 117
_source = random.randint(2, 0xFFFFFFFE)
_sequence = 0


def packet(mac: str | None, kind: int, payload: bytes = b"", *, source: int, sequence: int,
           ack: bool = False, reply: bool = False) -> bytes:
    flags = 1024 | 1 << 12 | (0 if mac else 1 << 13)        # protocol number, addressable, tagged (= everyone)
    who = bytes.fromhex(mac.replace(":", "")) if mac else bytes(6)
    return (struct.pack("<HHI", 36 + len(payload), flags, source) + who + bytes(8)
            + struct.pack("<BB", ack << 1 | reply, sequence) + struct.pack("<QHH", 0, kind, 0) + payload)


def parse(data: bytes) -> tuple[int, int, int, str, bytes] | None:
    """(kind, source, sequence, mac, payload), or None if it is not a LIFX packet."""
    if len(data) < 36 or struct.unpack_from("<H", data)[0] != len(data):
        return None
    return (struct.unpack_from("<H", data, 32)[0], struct.unpack_from("<I", data, 4)[0], data[23],
            data[8:14].hex(":"), data[36:])


def _request(bulb: Host, kind: int, payload: bytes = b"", want: int = ACK, tries: int = 3,
             timeout: float = 0.6) -> bytes | None:
    global _sequence
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _ in range(tries):
            _sequence = (_sequence + 1) % 256
            sequence = _sequence
            try:
                sock.sendto(packet(bulb.mac, kind, payload, source=_source, sequence=sequence,
                                   ack=want == ACK, reply=want != ACK), (bulb.host, bulb.port or PORT))
                deadline = time.monotonic() + timeout
                while (left := deadline - time.monotonic()) > 0:
                    sock.settimeout(left)
                    answer = parse(sock.recv(1024))
                    if answer and answer[:3] == (want, _source, sequence):
                        return answer[4]
            except OSError:         # timeout, or no route while the network is down
                continue
    return None


def get(bulb: Host) -> Light | None:
    data = _request(bulb, GET, want=STATE)
    if data is None:
        return None
    hue, sat, bri, kelvin, _, power = struct.unpack_from("<HHHHhH", data)
    return Light(power > 0, bri / 65535, kelvin, hue * 360 / 65536, sat / 65535)


def _set_color(bulb: Host, light: Light, ms: int) -> bool:
    return _request(bulb, SET_COLOR, struct.pack(
        "<BHHHHI", 0, round(light.hue / 360 * 65536) % 65536, round(light.sat * 65535), round(light.bri * 65535),
        light.kelvin, ms)) is not None


def _set_power(bulb: Host, on: bool, ms: int) -> bool:
    return _request(bulb, SET_POWER, struct.pack("<HI", 65535 if on else 0, ms)) is not None


def put(bulb: Host, light: Light, was_on: bool, ms: int) -> bool:
    """Fade a bulb to a state. One that is off gets its colour first, then fades up from black."""
    if not light.on:
        return _set_power(bulb, False, ms)
    return _set_color(bulb, light, ms if was_on else 0) and (was_on or _set_power(bulb, True, ms))


def discover(wait: float = 2.0, address: str = "255.255.255.255", port: int = PORT) -> Iterator[tuple[str, str, str]]:
    """(mac, ip, label) of every bulb that answers a broadcast. Broadcasts stay within one VLAN."""
    found: dict[str, str] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for n in range(3):
            sock.sendto(packet(None, GET_SERVICE, source=_source, sequence=n, reply=True), (address, port))
            deadline = time.monotonic() + wait / 3
            while (left := deadline - time.monotonic()) > 0:
                sock.settimeout(left)
                try:
                    data, sender = sock.recvfrom(1024)
                except TimeoutError:
                    break
                answer = parse(data)
                if answer and answer[0] == STATE_SERVICE and answer[1] == _source:
                    found[answer[3]] = sender[0]
    for mac, ip in found.items():
        data = _request(Host(mac, ip, mac=mac, port=port), GET, want=STATE)
        yield mac, ip, data[12:44].split(b"\0")[0].decode(errors="replace") if data else ""
