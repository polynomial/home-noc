"""What the lights should be doing at any moment. Pure functions of time; no I/O.

    red_from -> day        dim red: enough to see by, almost no blue
    day -> +10 min         sunrise: deep red-orange at 4% up to full cool white
    -> solar noon          100% cool white
    -> 30 min before sunset   100%, drifting slightly warmer
    -> sunset              fades to a dim, warm white
    -> lights_out          dimmer and warmer still, like candles
    lights_out ->          red again for red_minutes, then off

The day starts at the earlier of sunrise and `wake`, so that winter mornings
get light before the sun does, and ends at the later of sunset and `lights_out`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homenoc.inventory import InventoryError
from homenoc.lights.sun import sun_times

SUNRISE = dt.timedelta(minutes=10)
EVENING = dt.timedelta(minutes=30)
MORNING_K, AFTERNOON_K, DUSK_K, NIGHT_K, SUNRISE_K = 5500, 4500, 2200, 1900, 1900
WARMEST_K, COOLEST_K = 1500, 9000
SUNRISE_FROM, DUSK_LEVEL, NIGHT_LEVEL, RED_LEVEL = 0.04, 0.20, 0.12, 0.20


@dataclass(frozen=True)
class Light:
    """One state of a bulb: hue in degrees, everything else 0-1, white point in kelvin."""

    on: bool = True
    bri: float = 1.0
    kelvin: int = 3500
    hue: float = 0.0
    sat: float = 0.0

    def __str__(self) -> str:
        if not self.on:
            return "off"
        if self.sat > 0.5:
            name = "red" if min(self.hue % 360, 360 - self.hue % 360) < 10 else f"hue {self.hue:.0f}"
            return f"{self.bri:.0%} {name}"
        return f"{self.bri:.0%} {self.kelvin}K"


OFF = Light(on=False)
RED = Light(bri=RED_LEVEL, sat=1.0)


@dataclass(frozen=True)
class Settings:
    latitude: float
    longitude: float
    timezone: ZoneInfo
    wake: dt.time | None = None             # None: the day starts at sunrise
    lights_out: dt.time | None = None       # None: the day ends at sunset
    red_from: dt.time | None = None         # None: no red light before the day starts
    red_minutes: float = 0                  # red after lights-out
    presence: bool = False                  # only light the room while somebody is at the computer
    away_minutes: float = 5
    keep_minutes: float = 60                # how long a colour chosen after sunset is kept

    @classmethod
    def from_inventory(cls, lights: dict, site: dict) -> Settings:
        def clock(key: str) -> dt.time | None:
            try:
                return dt.time.fromisoformat(lights[key]) if lights.get(key) else None
            except (TypeError, ValueError):
                raise InventoryError(f'[lights] {key}: write the time as "HH:MM", with quotes') from None

        for key in ("latitude", "longitude"):
            if not isinstance(lights.get(key), (int, float)):
                raise InventoryError(f"[lights] needs {key}, in degrees (to the nearest degree is plenty)")
        if not site.get("timezone"):
            raise InventoryError('[lights] needs a timezone under [site], such as "Europe/London"')
        try:
            zone = ZoneInfo(site["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise InventoryError(f"[site] timezone: {site['timezone']!r} is not a known time zone") from None
        numbers = {k: float(lights[k]) for k in ("red_minutes", "away_minutes", "keep_minutes") if k in lights}
        return cls(lights["latitude"], lights["longitude"], zone, clock("wake"), clock("lights_out"),
                   clock("red_from"), presence=bool(lights.get("presence", False)), **numbers)


@dataclass(frozen=True)
class Day:
    red_from: dt.datetime | None
    start: dt.datetime
    noon: dt.datetime
    evening: dt.datetime
    sunset: dt.datetime
    lights_out: dt.datetime
    off: dt.datetime


def day_times(date: dt.date, s: Settings) -> Day:
    rise, noon, sunset = (t.astimezone(s.timezone) for t in sun_times(date, s.latitude, s.longitude))

    def at(clock: dt.time) -> dt.datetime:
        return dt.datetime.combine(date, clock, s.timezone)

    start = min(rise, at(s.wake)) if s.wake else rise
    out = max(sunset, at(s.lights_out)) if s.lights_out else sunset
    red = at(s.red_from) if s.red_from and at(s.red_from) < start else None
    return Day(red, start, noon, sunset - EVENING, sunset, out, out + dt.timedelta(minutes=s.red_minutes))


def lerp(a: float, b: float, f: float) -> float:
    return a + (b - a) * min(1.0, max(0.0, f))


def lightness(y: float) -> float:
    """CIE L* (0-100), which is roughly how bright luminance y (0-1) looks."""
    return 116 * y ** (1 / 3) - 16 if y > 0.008856 else 903.3 * y


def luminance(lstar: float) -> float:
    return ((lstar + 16) / 116) ** 3 if lstar > 8 else lstar / 903.3


def sunrise(p: float, tone: int = MORNING_K) -> Light:
    """The sunrise at progress p (0-1), ending at 100% of the bulb's own tone.

    Brightness is even in L*: a ramp that is linear in watts looks as if it jumps at the
    dim end. The colour starts as saturated red-orange and turns white over the first
    40%; the white point moves evenly in mireds (1e6 / kelvin), which is how the eye
    judges warmth.
    """
    early = min(1.0, p / 0.4)
    return Light(bri=min(1.0, luminance(lerp(lightness(SUNRISE_FROM), 100, p))),
                 kelvin=round(1e6 / lerp(1e6 / SUNRISE_K, 1e6 / tone, p)),
                 hue=lerp(12, 38, early) if early < 1 else 0.0, sat=(1 - early) ** 1.5)


def toned(light: Light, tone: int) -> Light:
    """Shift a white towards this bulb's tone, its colour at full day.

    A room where every bulb is the same white looks flat. The shift is complete in the
    morning and fades out as the schedule warms, so that by sunset all bulbs agree.
    """
    if not light.on or light.sat > 0:
        return light
    now, peak, dusk = 1e6 / light.kelvin, 1e6 / MORNING_K, 1e6 / DUSK_K
    weight = min(1.0, max(0.0, (dusk - now) / (dusk - peak)))
    return replace(light, kelvin=min(COOLEST_K, max(WARMEST_K, round(1e6 / (now + weight * (1e6 / tone - peak))))))


def target(now: dt.datetime, s: Settings, tone: int = MORNING_K, *, present: bool = True,
           sunrise_at: dt.datetime | None = None) -> Light:
    """What a bulb with this tone should be doing now, if nobody has touched it.

    sunrise_at is when a sunrise was started by somebody arriving, or by hand.
    """
    if s.presence and not present:
        return OFF
    day = day_times(now.date(), s)
    if sunrise_at and sunrise_at <= now < sunrise_at + SUNRISE:
        return sunrise((now - sunrise_at) / SUNRISE, tone)
    if day.red_from and day.red_from <= now < day.start:
        return RED
    if day.lights_out <= now < day.off:
        return RED
    if not day.start <= now < day.lights_out:
        return RED if s.presence else OFF       # up in the night: enough to see by, never white
    if now < day.start + SUNRISE:
        return sunrise((now - day.start) / SUNRISE, tone)
    if now < day.noon:
        white = Light(kelvin=MORNING_K)
    elif now < day.evening:
        white = Light(kelvin=round(lerp(MORNING_K, AFTERNOON_K, (now - day.noon) / (day.evening - day.noon))))
    elif now < day.sunset:
        f = (now - day.evening) / EVENING
        white = Light(bri=lerp(1.0, DUSK_LEVEL, f), kelvin=round(lerp(AFTERNOON_K, DUSK_K, f)))
    else:
        f = (now - day.sunset) / (day.lights_out - day.sunset)
        white = Light(bri=lerp(DUSK_LEVEL, NIGHT_LEVEL, f), kelvin=round(lerp(DUSK_K, NIGHT_K, f)))
    return toned(white, tone)
