import datetime as dt
import json
import time
from dataclasses import replace
from zoneinfo import ZoneInfo

import pytest

from homenoc.demo.bulb import FakeBulb
from homenoc.demo.world import demo_inventory
from homenoc.lights import lan
from homenoc.lights.controller import Controller, same
from homenoc.lights.schedule import OFF, RED, Light, Settings, day_times, lightness, sunrise, target, toned
from homenoc.lights.sun import sun_times

LONDON = ZoneInfo("Europe/London")
S = Settings(51.5, 0.0, LONDON, dt.time(7, 15), dt.time(21, 45), dt.time(6, 45), red_minutes=45)


def when(clock: str, day: str = "2026-01-15") -> dt.datetime:
    return dt.datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=LONDON)


@pytest.mark.parametrize(("place", "day", "rise", "sets"), [      # published almanac times, UTC
    ((51.48, 0.0), "2026-06-21", "03:43", "20:21"), ((51.48, 0.0), "2026-12-21", "08:04", "15:53"),
    ((-33.87, 151.21), "2026-12-21", "18:41", "09:05"), ((0.0, 0.0), "2026-03-20", "06:04", "18:11"),
])
def test_sun_times(place, day, rise, sets):
    for got, want in zip(sun_times(dt.date.fromisoformat(day), *place)[::2], (rise, sets), strict=True):
        h, m = map(int, want.split(":"))
        assert abs(got.hour * 60 + got.minute + got.second / 60 - h * 60 - m) < 2.5


def test_sun_never_sets_in_the_arctic():
    rise, _, sets = sun_times(dt.date(2026, 6, 21), 70, 25)
    assert sets - rise == dt.timedelta(hours=24)
    rise, _, sets = sun_times(dt.date(2026, 12, 21), 70, 25)
    assert sets == rise


def test_a_winter_day():
    assert target(when("05:00"), S) == OFF
    assert target(when("06:50"), S) == RED
    assert target(when("07:15"), S).bri == pytest.approx(0.04)
    assert target(when("09:00"), S) == Light(kelvin=5500)
    assert target(when("13:00"), S).kelvin < 5500
    assert target(when("18:00"), S).bri < 0.2 and target(when("18:00"), S).kelvin < 2200
    assert target(when("22:00"), S) == RED
    assert target(when("23:00"), S) == OFF


def test_summer_sunrise_comes_before_wake_and_red():
    day = day_times(dt.date(2026, 6, 21), S)
    assert day.red_from is None and day.start.hour == 4


def test_no_light_at_all_without_red_or_presence():
    plain = replace(S, red_from=None, red_minutes=0, lights_out=None, wake=None)
    assert target(when("20:00"), plain) == OFF


def test_schedule_never_jumps_during_the_day():
    t, last = when("07:15"), None
    while t < when("21:45"):
        light = target(t, S, 2700)
        if last:
            assert abs(lightness(light.bri) - lightness(last.bri)) < 13, t
            assert abs(1e6 / light.kelvin - 1e6 / last.kelvin) < 40, t
        t, last = t + dt.timedelta(minutes=1), light


def test_tone_is_full_by_day_and_gone_by_dusk():
    assert toned(Light(kelvin=5500), 2700).kelvin == 2700
    assert toned(Light(kelvin=2200), 2700).kelvin == 2200
    assert toned(RED, 2700) == RED
    assert sunrise(1, 2700) == Light(kelvin=2700)


class House:
    """A controller, real packets, pretend bulbs, and a clock that can be moved."""

    def __init__(self, tmp_path, **lighting):
        inv = demo_inventory()
        inv.lighting.update(lighting)
        self.fakes = [FakeBulb(b.mac, b.name, on=False) for b in inv.lights]
        inv.lights[:] = [replace(b, host="127.0.0.1", port=f.port) for b, f in zip(inv.lights, self.fakes, strict=True)]
        self.inv, self.path, self.now = inv, tmp_path / "state.json", when("12:00")
        self.start()

    def start(self):
        self.c = Controller(self.inv, self.path, clock=lambda: self.now)

    def at(self, clock, day="2026-01-15"):
        """Run the last tick before a time, then the one at it, as the daemon would."""
        for seconds in (-30, 0):
            self.now = when(clock, day) + dt.timedelta(seconds=seconds)
            self.c.tick(fade=0)
        return self.look()

    def look(self):
        return [lan.get(b) for b in self.inv.lights]

    def by_hand(self, n, light, was_on=True):
        assert lan.put(self.inv.lights[n], light, was_on, 0)


@pytest.fixture
def house(tmp_path):
    return House(tmp_path)


def test_follows_the_schedule(house):
    assert not any(b.on for b in house.at("05:00"))
    assert all(same(b, RED) for b in house.at("07:00"))
    assert [b.kelvin for b in house.at("09:00")] == [5500, 2700, 3500, 2200]
    assert not any(b.on for b in house.at("23:30"))


def test_turned_off_by_hand_stays_off_until_morning(house):
    house.at("09:00")
    house.by_hand(0, OFF)
    for clock in ("09:01", "13:00", "18:00", "22:00"):
        assert [b.on for b in house.at(clock)] == [False, True, True, True], clock
    assert not any(b.on for b in house.at("06:00", "2026-01-16"))
    assert all(b.on for b in house.at("08:00", "2026-01-16"))


def test_dimmed_by_hand_keeps_colour_until_sunset_and_brightness_all_evening(house):
    house.at("09:00")
    mine = Light(bri=0.4, kelvin=3000)
    house.by_hand(1, mine)
    assert same(house.at("10:00")[1], mine)
    assert same(house.at("15:00")[1], mine)
    evening = house.at("20:00")
    assert evening[1].bri == pytest.approx(0.4, abs=0.01) and evening[1].kelvin == pytest.approx(evening[0].kelvin, abs=30)
    assert same(house.at("22:00")[1], replace(RED, bri=0.4))
    assert not house.at("23:30")[1].on
    assert same(house.at("09:00", "2026-01-16")[1], Light(kelvin=2700))


def test_colour_chosen_in_the_evening_lasts_an_hour(house):
    house.at("19:00")
    house.by_hand(0, Light(bri=0.5, kelvin=4000))
    assert house.at("19:30")[0].kelvin == 4000
    late = house.at("20:30")[0]
    assert late.kelvin < 2300 and late.bri == pytest.approx(0.5, abs=0.01)


def test_change_during_sunrise_is_respected(house):
    house.at("07:18")
    house.by_hand(0, OFF)
    assert [b.on for b in house.at("07:24")] == [False, True, True, True]


def test_turned_on_in_the_night_is_left_alone_until_morning(house):
    house.at("02:00")
    lamp = Light(bri=0.3, kelvin=2700)
    house.by_hand(2, lamp, was_on=False)
    assert same(house.at("02:30")[2], lamp)


def test_resume_forgets_changes(house):
    house.at("09:00")
    house.by_hand(0, OFF)
    house.at("09:05")
    house.c.resume()
    assert all(b["live"] for b in house.c.overview()["bulbs"]) and house.c.overview()["bulbs"][0]["hand"] is None
    assert lan._request(house.inv.lights[0], lan.GET, want=lan.STATE)
    assert house.look()[0].on


def test_restart_does_not_mistake_its_own_work_for_a_person(house):
    house.at("09:00")
    house.start()
    house.at("20:00")
    assert not any(b["hand"] for b in house.c.overview()["bulbs"])


def test_bulb_back_from_the_wall_switch_rejoins_the_schedule(house):
    house.at("09:00")
    house.fakes[0].ignore = 3
    house.at("09:10")
    house.by_hand(0, Light(bri=1.0, kelvin=3500))      # what it does when power returns
    house.c.state["bulbs"][house.inv.lights[0].mac]["lost"] = True
    assert same(house.at("09:11")[0], Light(kelvin=5500))


def test_one_lost_packet_is_retried(house):
    house.at("09:00")
    house.fakes[0].ignore = 1
    assert same(house.at("20:00")[0], house.look()[0])
    assert not house.c.overview()["bulbs"][0]["hand"]


def test_set_and_step(house):
    house.at("09:00")
    house.c.set({"bri": 0.5, "kelvin": 3000})
    house.c.set({"step": -0.2})
    time.sleep(0.7)
    assert all(b.bri == pytest.approx(0.3, abs=0.01) and b.kelvin == 3000 for b in house.look())
    assert all(b["hand"] == "set by hand" for b in house.c.overview()["bulbs"])
    house.now += dt.timedelta(minutes=1)
    house.c.set({"on": False})
    house.c.set({"step": 0.2})
    assert not any(b.on for b in house.look())
    for bad in ({"power": 1}, {"bri": "1"}, {"on": 1}, {"bri": True}):
        with pytest.raises(ValueError):
            house.c.set(bad)


def test_presence(tmp_path):
    house = House(tmp_path, presence=True)
    assert not any(b.on for b in house.at("10:00"))
    house.now = when("10:00:10")
    house.c.seen(True)
    first = [house.c.planned(b, house.now) for b in house.inv.lights]
    assert all(b.bri < 0.05 for b in first)     # the first arrival of the morning gets a sunrise
    house.now = when("10:11")
    house.c.seen(True)
    house.c.tick(0)
    assert all(b.bri > 0.99 for b in house.look())
    house.c.seen(False)
    house.now = when("10:15")
    house.c.tick(0)
    assert all(b.on for b in house.look())
    house.now = when("10:17")
    house.c.tick(0)
    assert not any(b.on for b in house.look())
    house.now = when("10:30")
    house.c.seen(True)
    house.c.tick(0)
    assert all(b.bri > 0.99 for b in house.look())      # but only the first
    house.now = when("23:45")
    house.c.seen(True)
    house.c.tick(0)
    assert all(same(b, RED) for b in house.look())      # up late: red, never white


def test_state_file_is_plain_json(house):
    house.at("09:00")
    assert len(json.loads(house.path.read_text())["bulbs"]) == 4


def test_discover(house):
    fake = house.fakes[0]
    assert list(lan.discover(0.3, "127.0.0.1", fake.port)) == [(fake.mac, "127.0.0.1", "study-1")]
