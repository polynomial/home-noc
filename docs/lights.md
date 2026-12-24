# Lights

LIFX bulbs that follow the sun, controlled over the local network. The internet can be down.

`noc lights discover` finds the bulbs and prints their inventory entries. A broadcast does not leave its VLAN, so run it
from the network the bulbs are on. Give each bulb a fixed address in your router.

## The day

| When | Light |
|---|---|
| `red_from` until the day starts | dim red |
| the day starts: the earlier of sunrise and `wake` | ten minutes from deep red-orange to full cool white |
| until 30 minutes before sunset | full, drifting slightly warmer after noon |
| the last 30 minutes | fades to a dim, warm white |
| sunset until `lights_out` | dimmer and warmer still |
| the later of sunset and `lights_out` | dim red for `red_minutes`, then off |

`noc lights schedule` prints today's, and `noc lights schedule 2026-06-21` any other day's.

Bright, cool light early in the day and dim, warm light at night is what helps a body clock keep time. Red is there
because you can see by it and it contains almost none of the blue that tells the body it is morning. A few bulbs are
pleasant room light. They are not a medical light box.

A bulb's `kelvin` is its colour at full day. A room where every bulb is the same white looks flat, so give a few of them a
warmer tone. The difference fades out through the afternoon, and by sunset they all agree.

If no computer is involved, that is all there is to it. Leave out `wake` and the day starts at sunrise. Leave out
`red_from` or `red_minutes` and there is no red.

## People win

Every 30 seconds each bulb is asked what it is doing *before* it is told anything. If it is not doing what it was last
told, somebody changed it, and that is respected:

- **Turned off** by hand: it stays off until the next morning.
- **Dimmed or recoloured**: it stays exactly so until sunset. After that its colour follows the evening, but the
  brightness stays where it was put. A colour picked after sunset is kept for an hour first.
- **Resume schedule** on the page or in the menu forgets all of it at once.

It does not matter how the change was made: the page, the LIFX app, a voice assistant or a switch. Something changed at
01:00 belongs to the evening before.

Two things look like a person and are not. A half-finished fade is one, so every fade is over before the next look. A lost
packet is the other: if a bulb still shows exactly what it showed before the last command, the command is sent again.

Turn off any schedule for the same bulbs in the LIFX app, *Day & Dusk* included. This program cannot tell it from a person.

## Only while somebody is there

With `presence = true`, the lights are on only while a computer says that somebody is using it. They go off
`away_minutes` (5) after the last sign of life. The first arrival of the morning gets a ten-minute sunrise instead of
full light at once. At night, being there means dim red and never white.

The computer has to say so. On a Mac, LightBar does:

```sh
git clone https://github.com/polynomial/home-noc && cd home-noc
mac/install.sh http://mon.local/lights/
```

It builds a small menu bar app with Apple's own compiler (`xcode-select --install` if you do not have it) and starts it
now and at every login. It offers the same buttons as the page. While the Mac is unlocked with its screens on it says so
once a minute, and it says once when it locks. macOS asks whether it may find devices on your local network; without that
it cannot reach the monitor. `mac/install.sh --uninstall` removes it.

Anything else that can make an HTTP request will do as well, at least once every `away_minutes`:

```sh
curl -X POST -H 'X-Home-Noc: 1' -d '{"here": true}' http://mon.local/lights/api/presence
```

## The API

`GET api/state` returns everything the page shows. The others are `POST`, take JSON, and need the header `X-Home-Noc: 1`,
which stops other web sites from pressing the buttons through your browser.

| Path | Body |
|---|---|
| `api/set` | any of `on`, `bri` (0 to 1), `step` (added to the brightness), `kelvin`, `hue` (0 to 360), `sat` (0 to 1) |
| `api/resume` | `{}` |
| `api/sunrise` | `{}` |
| `api/presence` | `{"here": true}` or `{"here": false}` |

## A note on what this gives away

`wake`, `lights_out` and `presence` describe when you get up, go to bed and leave the house. Do not publish your
inventory, and see [security.md](security.md).
