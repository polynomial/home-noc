# home-noc

A small network operations centre for one house. It watches everything on the network, draws the map, backs up every
device's configuration to git, and remembers what the power did while you were asleep.

One TOML file describes the network. A command line tool, a set of web pages and a NixOS module all read it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.png">
  <img src="docs/images/dashboard-light.png" alt="Dashboard: 15 of 16 devices answering, the doorbell down for 12 minutes, and the age of each configuration backup">
</picture>

## Try it without any hardware

```sh
nix run github:polynomial/home-noc#demo
```

Open <http://localhost:8080>. Behind it is a made-up house: a pretend router, switches that speak telnet, a UPS and
LIFX bulbs, all on your own computer. The real code talks to them, and nothing on your network is touched. Every
screenshot on this page was taken from it.

Without Nix, any Python from 3.12 on will do. There are no dependencies.

```sh
git clone https://github.com/polynomial/home-noc && cd home-noc
python3 -m homenoc demo
```

The command line tool has the same demo: put `--demo` in front of any command.

## Why

Home networks fail quietly. A cable drops a link to 100 Mbps, the switch that nobody backed up dies, the lights
blink at 3 am and in the morning something is off and nobody knows why. Each of those is easy to answer if something
was watching, and close to impossible afterwards.

So this does a few things, and tries to do them properly:

- **Backups you can trust.** A half-finished export never replaces a good one, a commit means the configuration really
  changed, and the age of every backup is on the front page.
- **Answers instead of graphs.** "Which port is the printer on?" and "did the power go out last night?" get a sentence.
- **Rebuildable.** The monitor is a NixOS machine described by a flake and the inventory. Putting it back on a new card is
  three steps: [docs/restore.md](docs/restore.md).

## What you get

### Which port is that thing plugged into?

`noc whereis` follows a device from the router through every switch. `noc leases --missing` lists whatever joined the
network that you have not written down. `noc check` is for before and after you change something.

![Terminal: noc whereis printer, noc leases --missing and noc check](docs/images/cli-dark.png)

### A map that draws itself

`noc map` works the wiring out from the address tables of the router and switches. Orange means the inventory does not
know it.

![Map: the gateway, two switches and the devices on each port](docs/images/map.svg)

### Backups with a memory

`noc backup` saves the router, the switches, the UniFi controller and the monitor itself into one private git
repository. Timestamps that change on every export are taken out, so `git log` on a device is the list of times
somebody changed it. Passwords are taken out too.

![Terminal: noc backup finds one device changed, and git shows the two lines that were added](docs/images/backup-dark.png)

Getting them back is written down, and the router part was rehearsed on a blank virtual router:
[docs/restore.md](docs/restore.md).

### What did the power do last night?

Most home UPSes keep no history. This asks the UPS once a second, logs every switch to battery and every voltage
correction, and shuts the monitor down cleanly before the battery is empty.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/power-dark.png">
  <img src="docs/images/power-light.png" alt="Power page: current load and runtime, a table of power events, and charts of voltage, load and battery charge">
</picture>

### Which Wi-Fi channel is quiet?

An hourly survey of the networks in range, kept for a year.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/wifi-dark.png">
  <img src="docs/images/wifi-light.png" alt="Wi-Fi survey: channels in use on 2.4 and 5 GHz, and signal strength over a week">
</picture>

### Lights that follow the sun, and give way to people

LIFX bulbs go from cool white in the morning to candlelight at night, over the local network with no cloud. Change one
by hand and it stays how you left it. [docs/lights.md](docs/lights.md) explains the rules, and the optional Mac menu bar
app that turns the lights on when you sit down.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lights-dark.png">
  <img src="docs/images/lights-light.png" alt="Lights page: the day's brightness and colour as a curve, and the four bulbs">
</picture>

### And the usual

SmokePing for latency history, Prometheus and Grafana for traffic per port and per device. The module generates their
configuration from the same inventory, so a new device shows up everywhere after one edit.

## How it fits together

```mermaid
flowchart LR
    inv[inventory.toml] --> cli[noc command]
    inv --> mod[NixOS module]
    subgraph mon[the monitor, such as a Raspberry Pi]
        mod --> dash[dashboard]
        mod --> bak[daily backup]
        mod --> power[power log]
        mod --> lights[lights]
        mod --> wifi[Wi-Fi survey]
        mod --> graphs[SmokePing, Prometheus, Grafana]
    end
    cli -- SSH --> router[MikroTik router]
    cli -- telnet --> switches[TP-Link switches]
    bak -- SSH, telnet --> devices[router, switches, UniFi]
    bak --> git[(private git repository)]
    power -- USB, through NUT --> ups[UPS]
    lights -- UDP on the LAN --> bulbs[LIFX bulbs]
```

About 3,400 lines of Python with nothing but the standard library, and no JavaScript dependencies.

## Set it up

You can stop after any step and have something useful.

**1. Describe your network.** Start from the example, which explains every field:

```sh
curl -LO https://raw.githubusercontent.com/polynomial/home-noc/main/examples/inventory.toml
$EDITOR inventory.toml
```

Every section is optional. With only a few `[[device]]` entries, `noc status` already works. With a `[router]`,
`noc leases --toml` prints the entries for everything it finds, ready to paste.

**2. Use the command line.** From this directory, or with the file in `~/.config/home-noc/inventory.toml`:

```sh
nix profile add github:polynomial/home-noc        # or: pipx install git+https://github.com/polynomial/home-noc
noc status
noc backup
```

The router needs a user that can only read. [docs/install.md](docs/install.md) has the three lines to make one, and
what to turn on in the switches and the UniFi console.

**3. Run the monitor.** On any NixOS 26.11 machine that is always on, add the module and pick the parts you want:

```nix
services.home-noc = {
  enable = true;
  inventory = ./inventory.toml;
  openFirewall = true;
  backup.enable = true;
  latency.enable = true;
  metrics.enable = true;
  ups.enable = true;
};
```

The whole flake, the keys and the passwords are in [docs/install.md](docs/install.md#the-monitor).

## When things go wrong

Most of the work is in what happens on a bad day. The full list, with the reasons, is in
[docs/design.md](docs/design.md).

| What happens | How it is noticed | What it does |
|---|---|---|
| A router export is cut off halfway | It lacks the sections every router has, or is under half the old size | Refuses it and keeps the last good one |
| One switch is off during the backup | That device fails | Backs up the others, then fails the run so systemd shows it |
| Backups quietly stop | Age on the dashboard, `noc backup --max-age 3`, and a Prometheus metric | Tells you, by device |
| The power goes out for long | The UPS reports a low battery | Shuts the monitor down cleanly |
| The monitor itself was down | A hole in the samples | Logs "no data" for that stretch, so silence never looks like good news |
| Somebody dims a lamp | The bulb is not what was last sent | Leaves it alone until you say otherwise, or morning |
| Another switch takes over the spanning tree | `noc check` | Gives the other bridge's ID, and what to change |

## What it has been run on

| Part | Real hardware | Automated test |
|---|---|---|
| MikroTik router, RouterOS 7.20 | read-only commands, backup, exporter | pretend router |
| Restoring a router backup | RouterOS 7.20 virtual machine | no |
| TP-Link SG2008 switches | read-only commands, backup | pretend switch, over telnet |
| UniFi OS controller backup | **not yet** | pretend console |
| LIFX bulbs | reading and discovery only, with this version | pretend bulbs, over UDP |
| UPS | through NUT's `usbhid-ups` driver, with the logger this one is based on | NUT's dummy driver |
| NixOS module | **not yet**, on a physical machine | boots in a virtual machine with everything on |

This started as a pile of scripts with one house's addresses written into them. That house still runs those scripts
every day. This repository is the same ideas rewritten around an inventory, which is why the table is careful about
what has met real hardware. If you run it on something that is not listed, an issue saying so is welcome.

## Limits

- It is for one house and one trusted network. The web pages have no login: do not forward them to the internet.
- `noc check` tells you that something broke. It does not put it back.
- TP-Link's switches are managed over telnet, and SNMP v2c is plain text. Keep both on a network you trust.
- Taking passwords out of backups is a safety net. The backup repository should still be private.
- The UniFi backup is an opaque file with every secret in it. It is kept next to the repository, never in it.

[docs/security.md](docs/security.md) has the rest: who can do what, and which data is more sensitive than it looks.

## Working on it

```sh
nix develop
pytest                                 # seconds; needs no hardware
ruff check .
nix flake check -L                     # on Linux, also boots the virtual machine
python3 tools/screenshots.py           # retake every picture on this page
```

`tools/pii_scan.py` runs in CI and fails if an address, a MAC or an e-mail outside the ranges reserved for
documentation gets in. [docs/security.md](docs/security.md#keeping-your-house-out-of-a-public-fork) shows how to use it
if you publish a fork.

[MIT licence](LICENSE). Changes are in [CHANGELOG.md](CHANGELOG.md).
