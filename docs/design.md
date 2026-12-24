# Design notes

Why things are the way they are, mostly learned the hard way.

## One inventory

An address is written down once. The command line, the services, SmokePing's targets, Prometheus's scrape list and the map's
labels all come from the same file, so they cannot disagree. The file never holds a secret, which means it can go in the
Nix store, and an entry with a `password` in it is refused.

## Failure modes

| Symptom | Detection | Action |
|---|---|---|
| **An export is cut off** by a timeout or a full disk | A RouterOS export must have `/interface` or `/ip`; a switch's must reach `end`; neither may shrink below half | Refused; the last good file stays. `--force` when it really did shrink |
| **Every backup is a "change"**, because the export has the time in it | | The timestamp is taken out before comparing, along with log lines the switch mixes into its output |
| **A backup run dies between writing and committing** | The next run finds the file staged | Committed then |
| **A push fails** because the internet is down | git's exit status | The run fails, the local copy counts as good, and the next run pushes even if nothing changed |
| **A device stops being backed up** and nobody notices | Every device has its own time of last success | On the dashboard, in `--max-age`, and as `noc_backup_last_success_timestamp_seconds` |
| **A password in two places**: redacted as `password = "x"`, and left in a command line further down | | Every value found is removed wherever else it appears in the file |
| **The power blinks** for a second | The UPS is asked every second | Logged with its length. Shorter ones may be missed, and the page says so |
| **The monitor was off** during the outage | A hole of more than three minutes in the samples | Logged as "no data". The absence of an event is never shown as good news |
| **The UPS cable falls out** | No answer for 20 seconds | Logged as "lost contact", and shown instead of the last numbers |
| **The low-battery shutdown takes the NAS with it** | | Cutting the outlets is off unless you ask for it: [install.md](install.md#a-ups) |
| **A switch elects itself root** of the spanning tree and traffic takes a detour | `noc check` asks the router whether it is the root | Fails, and gives the other bridge's ID |
| **Two cables make a loop** | The router logs "looped packet" | `noc check` fails and names the port |
| **A cable goes bad** and the port drops to 100 Mbps | `noc ports` colours it | You replace the cable |
| **The router's DNS is broken, but this computer's cache hides it** | `noc check` sends its own query straight to the router | Fails |
| **The lights fight the people** | Each bulb is asked before it is told | [lights.md](lights.md#people-win) |
| **Busy devices fill Prometheus** with a series each | | Only the 25 busiest devices are exported |

## Finding the port

Each switch has a table of which address it saw on which port. A device is seen on many ports, since every switch on the
way sees it. The tables are combined into a tree: a port behind which another known switch sits is a link, and the device
is on the last port that is not one. This needs the MAC addresses of the switches in the inventory.

Tables forget a silent device after about five minutes. `whereis` says so instead of guessing.

## No dependencies

RouterOS turns any table into JSON over SSH (`:serialize`, since 7.13), so there is no need for its API service or a client
library. The switches need a telnet client of a few dozen lines, since Python dropped its own. The LIFX protocol is a
struct and a UDP socket. The web pages are one HTML file each. What is left is Python's standard library, which will
still run this in ten years.

`ssh`, `ping` and `git` are run as programs. They already handle keys, privileges and history better than a rewrite would.

## The demo is the test bench

The pretend house speaks the real protocols: telnet with its pager and option negotiation, NUT's text protocol, LIFX
packets over UDP. Only SSH is short-circuited: the router's and the console's answers come from a function. The tests, the
demo and the screenshots use the same one. So a screenshot cannot show something the code does not do, and there is no
real network in this repository to leak.

The NixOS test boots a machine with every service on, puts a pretend UPS on battery, watches the event appear, and then
runs the battery down and waits for the machine to switch itself off.

## Left out on purpose

- **Alerts by mail or phone.** The metrics are there. Grafana can send them, and everybody wants a different way.
- **Changing devices.** `noc` only reads from the router and the switches. A tool that can break the network needs far more
  care than one that looks.
- **Where traffic goes.** Per device, yes. Per destination is a browsing history: see [security.md](security.md).
