"""Weeks of invented UPS and Wi-Fi history, so the pages have something to show."""

from __future__ import annotations

import math
import random
from pathlib import Path

from homenoc.services import wifi_survey

DAY = 86400


def power(ups_power, now: float, days: int = 8) -> None:
    """Fill the logger's directory: mains wobble, two boosts, one 7-minute outage and one blink."""
    rng = random.Random(7)
    start = int(now - days * DAY) // 60 * 60
    outage, blink = now - 0.4 * DAY, now - 3.2 * DAY
    boosts = [(now - 1.7 * DAY, 412), (now - 5.1 * DAY, 95)]
    charge = 100.0

    def episode(kind: str, t: float, dur: float, **ends) -> None:
        ups_power.append_json(ups_power.EVENTS, {"ev": "start", "t": round(t, 1), "kind": kind, "start": round(t, 1),
                                                 "vin": ends.get("vin_min"), "charge": 100, "load": 17, "watts": 153})
        ups_power.append_json(ups_power.EVENTS, {"ev": "end", "t": round(t + dur, 1), "kind": kind,
                                                 "start": round(t, 1), "dur": dur, **ends})

    ups_power.append_json(ups_power.EVENTS, {"ev": "note", "t": start, "kind": "logger", "note": "logger started"})
    episode("boost", boosts[1][0], boosts[1][1], vin_min=196)
    episode("battery", blink, 3.0, vin_min=0, charge_min=100, watts_max=158)
    episode("boost", boosts[0][0], boosts[0][1], vin_min=193)
    episode("battery", outage, 431.0, vin_min=0, charge_min=83, watts_max=171)
    for t in range(start, int(now) // 60 * 60, 60):
        hour = (t % DAY) / 3600
        volts = 231 + 3 * math.cos((hour - 4) / 24 * 2 * math.pi) + rng.gauss(0, 0.6)
        watts = 118 + 46 * max(0, math.sin((hour - 7) / 15 * math.pi)) * (7 < hour < 22) + rng.gauss(0, 4)
        status, low = "OL", volts - abs(rng.gauss(0, 1.2))
        if outage <= t < outage + 431:
            status, charge, volts, low = "DISCHRG OB", max(83, charge - 2.5), 0, 0
        elif charge < 100:
            status, charge = "CHRG OL", min(100, charge + 0.18)
        if any(b <= t < b + d for b, d in boosts):
            status, volts, low = "BOOST OL", 198, 193
        v = [round(low), round(volts, 1), round(volts + (abs(rng.gauss(0, 1)) if volts else 0))]
        w = [round(watts - 5), round(watts, 1), round(watts + 9)]
        ups_power.append_json(ups_power.sample_path(t), {
            "t": t, "vi": v, "ld": [round(x / 9) for x in w], "w": w, "vo": 230, "ch": round(charge),
            "rt": round(2880 * charge / 100 * 150 / watts), "bv": 26, "st": status, "n": 60})


NETWORKS = [    # ssid, mac suffix, band, channel, typical dBm, security
    ("Example House", "60", "5", 44, -43, "WPA2/3"), ("Example House", "61", "2.4", 1, -48, "WPA2/3"),
    ("Example House IoT", "62", "2.4", 1, -49, "WPA2"), ("Neighbour A", "b1", "2.4", 6, -67, "WPA2"),
    ("Neighbour A", "b2", "5", 100, -78, "WPA2"), ("Neighbour B", "b3", "2.4", 11, -74, "WPA2"),
    ("Neighbour C", "b4", "2.4", 9, -80, "WPA2/3"), ("Neighbour D", "b5", "5", 149, -84, "WPA3"),
    ("", "b6", "2.4", 6, -82, "WPA2"),
]


def wifi(root: Path, now: float, days: int = 30) -> None:
    rng = random.Random(11)
    for i in range(days * 24, -1, -1):
        t = now - i * 3600
        nets = []
        for ssid, suffix, band, ch, dbm, sec in NETWORKS:
            # Neighbour A moved channel ten days ago; quiet networks drop out now and then.
            if dbm < -76 and rng.random() < 0.2:
                continue
            level = dbm + 2.5 * math.sin(t / DAY * 2 * math.pi + int(suffix, 16)) + rng.gauss(0, 1.4)
            nets.append({"bssid": f"00:00:5e:00:53:{suffix}", "ssid": ssid, "band": band,
                         "ch": 3 if suffix == "b1" and i > 240 else ch, "dbm": round(level), "sec": sec})
        wifi_survey.save(sorted(nets, key=lambda n: -n["dbm"]), t, root)


def pings(pinger, now: float) -> None:
    for i in range(60, 0, -1):
        rng = random.Random(i)
        for h in pinger.hosts:
            base = pinger_base(h.name)
            ms = round(base * rng.uniform(0.75, 1.5) + (rng.random() < 0.05) * base * 3, 1)
            lost = (h.name == "speaker" and i in (22, 23, 41)) or (h.name == "doorbell" and i <= 24)
            pinger.samples[h.name].append(None if lost else ms)
    pinger.down_since["doorbell"] = now - 24 * 30
    pinger.updated = now


def pinger_base(name: str) -> float:
    return {"tv": 2.4, "speaker": 4.8, "thermostat": 3.6, "doorbell": 5.2, "laptop": 3.0,
            "Cloudflare": 9.1}.get(name, 0.5)
