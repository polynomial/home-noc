"""Sunrise, solar noon and sunset from NOAA's equations; good to about a minute."""

from __future__ import annotations

import datetime as dt
from math import acos, asin, cos, degrees, radians, sin, tan


def sun_times(day: dt.date, lat: float, lon: float) -> tuple[dt.datetime, dt.datetime, dt.datetime]:
    """(sunrise, noon, sunset) in UTC. Near the poles the day is clamped to 0 or 24 hours."""
    noon_utc = dt.datetime.combine(day, dt.time(12), dt.UTC) - dt.timedelta(minutes=4 * lon)
    century = ((noon_utc - dt.datetime(2000, 1, 1, 12, tzinfo=dt.UTC)).total_seconds() / 86400) / 36525
    mean_long = radians((280.46646 + century * (36000.76983 + 0.0003032 * century)) % 360)
    anomaly = radians(357.52911 + century * (35999.05029 - 0.0001537 * century))
    eccentricity = 0.016708634 - century * (0.000042037 + 0.0000001267 * century)
    centre = (sin(anomaly) * (1.914602 - century * (0.004817 + 0.000014 * century))
              + sin(2 * anomaly) * (0.019993 - 0.000101 * century) + sin(3 * anomaly) * 0.000289)
    node = radians(125.04 - 1934.136 * century)
    longitude = radians(degrees(mean_long) + centre - 0.00569 - 0.00478 * sin(node))
    tilt = radians(23.439291 - 0.0130042 * century + 0.00256 * cos(node))
    declination = asin(sin(tilt) * sin(longitude))
    y = tan(tilt / 2) ** 2
    equation_min = 4 * degrees(y * sin(2 * mean_long) - 2 * eccentricity * sin(anomaly)
                               + 4 * eccentricity * y * sin(anomaly) * cos(2 * mean_long)
                               - y * y / 2 * sin(4 * mean_long) - 1.25 * eccentricity**2 * sin(2 * anomaly))
    # 90.833: the sun's upper edge at the horizon, allowing for refraction
    cos_hour = cos(radians(90.833)) / (cos(radians(lat)) * cos(declination)) - tan(radians(lat)) * tan(declination)
    half_day = dt.timedelta(minutes=4 * degrees(acos(min(1.0, max(-1.0, cos_hour)))))
    noon = noon_utc - dt.timedelta(minutes=equation_min)
    return noon - half_day, noon, noon + half_day
