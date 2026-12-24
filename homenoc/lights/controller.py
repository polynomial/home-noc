"""Keeps the bulbs on the schedule without fighting the people in the room.

Every 30 seconds each bulb is asked for its state before it is told anything.
If it is not what was last sent, somebody changed it, and that change wins:

  * turned off by hand: stays off until the next morning, or Resume;
  * dimmed or recoloured: kept exactly as set until sunset, after which the
    colour follows the schedule but the brightness stays where it was put.
    A colour chosen after sunset is kept for keep_minutes first.

Each fade ends before the next look, so a half-finished fade is never mistaken
for a person. The state is a small JSON file, so a restart changes nothing.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

from homenoc.inventory import Host, Inventory, InventoryError
from homenoc.lights import lan
from homenoc.lights.schedule import (
    COOLEST_K,
    MORNING_K,
    OFF,
    SUNRISE,
    WARMEST_K,
    Light,
    Settings,
    day_times,
    target,
)

TICK_S = 30
FADE_MS = 25_000
QUICK_MS = 600
MORNING_ENDS = dt.time(11)      # arriving after this is not getting up
NIGHT_ENDS = dt.timedelta(hours=4)      # something done at 01:00 belongs to the evening before


def same(a: Light, b: Light) -> bool:
    """Equal, give or take the bulb's rounding."""
    if not (a.on and b.on):
        return a.on == b.on
    if abs(a.bri - b.bri) >= 0.03 or abs(a.sat - b.sat) >= 0.05:
        return False
    if max(a.sat, b.sat) >= 0.05 and abs((a.hue - b.hue + 180) % 360 - 180) >= 10:
        return False
    return min(a.sat, b.sat) >= 0.95 or abs(a.kelvin - b.kelvin) < 100


class Controller:
    def __init__(self, inv: Inventory, state: Path, *, clock: Callable[[], dt.datetime] | None = None,
                 get: Callable = lan.get, put: Callable = lan.put):
        if not inv.lights:
            raise InventoryError("no [[light]] entries in the inventory; `noc lights discover` prints them")
        for b in inv.lights:
            if not b.mac:
                raise InventoryError(f"light {b.name!r} needs a mac")
        self.settings = Settings.from_inventory(inv.lighting, inv.site)
        self.bulbs, self.path, self.get, self.put = inv.lights, state, get, put
        self.clock = clock or (lambda: dt.datetime.now(self.settings.timezone))
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.live: dict[str, Light | None] = {}
        try:
            self.state = json.loads(state.read_text())
        except (OSError, ValueError):
            self.state = {}
        self.state.setdefault("bulbs", {})

    # ---- helpers

    def tone(self, bulb: Host) -> int:
        return int(bulb.extra.get("kelvin", MORNING_K))

    def _time(self, key: str) -> dt.datetime | None:
        value = self.state.get(key)
        return dt.datetime.fromisoformat(value).astimezone(self.settings.timezone) if value else None

    def present(self, now: dt.datetime) -> bool:
        seen = self._time("seen")
        return bool(seen) and now - seen < dt.timedelta(minutes=self.settings.away_minutes)

    def planned(self, bulb: Host, now: dt.datetime) -> Light:
        return target(now, self.settings, self.tone(bulb), present=self.present(now), sunrise_at=self._time("sunrise"))

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        os.replace(tmp, self.path)

    @staticmethod
    def _night(now: dt.datetime) -> str:
        return (now - NIGHT_ENDS).date().isoformat()

    # ---- the loop

    def _by_hand(self, b: dict, live: Light, now: dt.datetime, plan: Light) -> None:
        sunset = day_times(now.date(), self.settings).sunset
        until = sunset if now < sunset else now + dt.timedelta(minutes=self.settings.keep_minutes)
        b["hand"] = {"light": asdict(live), "until": until.isoformat(), "night": self._night(now),
                     "while_off": live.on and not plan.on}
        b["sent"] = asdict(live)

    def _wanted(self, b: dict, plan: Light, now: dt.datetime) -> Light | None:
        """The schedule, adjusted for what was set by hand. None: leave the bulb alone."""
        hand = b.get("hand")
        if not hand:
            return plan
        chosen = Light(**hand["light"])
        if not chosen.on:
            return None
        if not plan.on:
            return None if hand["while_off"] else OFF
        hand["while_off"] = False
        if now < dt.datetime.fromisoformat(hand["until"]):
            return chosen
        return replace(plan, bri=chosen.bri)

    def _tick_bulb(self, bulb: Host, now: dt.datetime, fade: int) -> None:
        b = self.state["bulbs"].setdefault(bulb.mac, {})
        live = self.live[bulb.mac] = self.get(bulb)
        if live is None:
            if not b.get("lost"):
                print(f"{bulb.name}: not answering", flush=True)
            b["lost"] = True        # off at the wall, probably; it comes back in whatever state it likes
            return
        plan, sent = self.planned(bulb, now), Light(**b["sent"]) if b.get("sent") else None
        fading = b.get("settled") and now < dt.datetime.fromisoformat(b["settled"])
        back = b.pop("lost", False)
        if back and live.on and b.get("hand") and not b["hand"]["light"]["on"]:
            del b["hand"]           # switched back on at the wall
        if sent and not back and not fading and not same(live, sent):
            before = Light(**b["before"]) if b.get("before") else None
            if before and same(live, before):
                print(f"{bulb.name}: still {live}; sending again", flush=True)      # a lost packet, not a person
            else:
                self._by_hand(b, live, now, plan)
                print(f"{bulb.name}: {live}, set by hand", flush=True)
        b.pop("before", None)
        wanted = self._wanted(b, plan, now)
        if wanted is None or (wanted == sent and same(live, wanted)):
            return
        if not sent or sent.on != wanted.on:
            print(f"{bulb.name}: {live} -> {wanted}", flush=True)
        if self.put(bulb, wanted, live.on, fade):
            b["sent"] = asdict(wanted)
            b["settled"] = (now + dt.timedelta(milliseconds=fade)).isoformat()
            if not fading and not same(live, wanted):
                b["before"] = asdict(live)

    def tick(self, fade: int = FADE_MS) -> None:
        with self.lock:
            now = self.clock()
            day = day_times(now.date(), self.settings)
            for b in self.state["bulbs"].values():
                if b.get("hand") and b["hand"]["night"] != self._night(now) and now >= day.start:
                    del b["hand"]       # a new morning
            with ThreadPoolExecutor(len(self.bulbs)) as pool:
                list(pool.map(lambda bulb: self._tick_bulb(bulb, now, fade), self.bulbs))
            self._save()

    def run(self) -> None:
        while True:
            started = time.monotonic()
            try:
                self.tick()
            except Exception as e:      # try again in 30 s, whatever happened
                print(f"lights: {e!r}", flush=True)
            self.wake.wait(max(1.0, TICK_S - (time.monotonic() - started)))
            self.wake.clear()

    # ---- things people do

    def seen(self, here: bool) -> dict:
        """A heartbeat from the computer: here=True while it is unlocked, False once as it locks."""
        with self.lock:
            now = self.clock()
            was = self.present(now)
            if here or was:
                self.state["seen"] = now.isoformat()
            day = day_times(now.date(), self.settings)
            arrived = here and not was
            if arrived and day.start <= now and now.time() < MORNING_ENDS and self.state.get("up") != now.date().isoformat():
                self.state.update(up=now.date().isoformat(), sunrise=now.isoformat())
            self._save()
        if arrived:
            self.wake.set()
        return {"present": here}

    def resume(self) -> dict:
        """Back to the plain schedule: forget changes by hand and any running sunrise."""
        with self.lock:
            self.state.pop("sunrise", None)
            for b in self.state["bulbs"].values():
                b.pop("hand", None)
                b.pop("sent", None)
        self.tick(2000)
        return self.overview()

    def start_sunrise(self) -> dict:
        with self.lock:
            now = self.clock()
            self.state.update(sunrise=now.isoformat(), seen=now.isoformat())
            for b in self.state["bulbs"].values():
                b.pop("hand", None)
                b.pop("sent", None)
        self.tick(2000)
        return self.overview()

    def set(self, change: dict) -> dict:
        """Change every bulb now, as if by hand. Keys: on, bri, step (added to bri), kelvin, hue, sat."""
        limits = {"bri": (0.01, 1), "step": (-1, 1), "kelvin": (WARMEST_K, COOLEST_K), "hue": (0, 360), "sat": (0, 1)}
        clean: dict = {}
        for key, value in change.items():
            if key == "on" and isinstance(value, bool):
                clean[key] = value
            elif key in limits and isinstance(value, (int, float)) and not isinstance(value, bool):
                clean[key] = min(limits[key][1], max(limits[key][0], value))
            else:
                raise ValueError(f"cannot set {key} to {value!r}")
        if "kelvin" in clean:
            clean["kelvin"] = round(clean["kelvin"])
            clean.setdefault("sat", 0.0)
        step = clean.pop("step", 0)

        def one(bulb: Host) -> None:
            live = self.live[bulb.mac] = self.get(bulb)
            if live is None or (step and not live.on):
                return
            b = self.state["bulbs"].setdefault(bulb.mac, {})
            if b.get("sent") and now < dt.datetime.fromisoformat(b["settled"]):
                live = Light(**b["sent"])       # pressed twice: step from where the fade is going, not from halfway
            new = replace(live, **{"on": True, **clean})
            if step:
                new = replace(new, bri=min(1.0, max(0.02, live.bri + step)))
            if self.put(bulb, new, live.on, QUICK_MS):
                self._by_hand(b, new, now, self.planned(bulb, now))
                b["settled"] = (now + dt.timedelta(milliseconds=QUICK_MS)).isoformat()
                b.pop("before", None)
                self.live[bulb.mac] = new

        with self.lock:
            now = self.clock()
            with ThreadPoolExecutor(len(self.bulbs)) as pool:
                list(pool.map(one, self.bulbs))
            self._save()
        return self.overview()

    # ---- looking

    def overview(self) -> dict:
        now = self.clock()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        plain = replace(self.settings, presence=False)
        curve = [{"m": m, **asdict(target(midnight + dt.timedelta(minutes=m), plain))} for m in range(0, 1440, 2)]
        day = day_times(now.date(), self.settings)
        rising = self._time("sunrise")
        bulbs = []
        for bulb in self.bulbs:
            b, live = self.state["bulbs"].get(bulb.mac, {}), self.live.get(bulb.mac)
            hand = b.get("hand")
            bulbs.append({"name": bulb.name, "live": asdict(live) if live else None,
                          "text": str(live) if live else "not answering",
                          "plan": str(self.planned(bulb, now)), "tone": self.tone(bulb),
                          "hand": None if not hand else "off until morning" if not hand["light"]["on"] else "set by hand"})
        return {"now": now.hour * 60 + now.minute, "clock": f"{now:%H:%M}", "curve": curve, "bulbs": bulbs,
                "times": {k: f"{v:%H:%M}" for k, v in vars(day).items() if v},
                "presence": self.settings.presence, "present": self.present(now),
                "sunrise": bool(rising and rising <= now < rising + SUNRISE)}
