# Security and privacy

This is made for one house and a network you trust. Know what it can do before you turn it on.

## What the monitor can reach

| Access | How far it goes |
|---|---|
| Router | an SSH key for a user that can only read ([how](install.md#mikrotik-router)) |
| Switches | the administrator's password. These switches have nothing smaller to give out for this |
| UniFi console | **an SSH key for root**, the only user the console lets in |
| UPS | through NUT on the same machine |
| Bulbs | anyone on the bulbs' network can control them anyway: the LIFX protocol has no password |

Whoever controls the monitor controls the UniFi console and the switches. If that is too much, leave those entries out of
the monitor's inventory and back them up from your own computer.

The services run as their own user, with a read-only view of the system and no extra privileges. The Wi-Fi survey also gets
`CAP_NET_ADMIN`, which scanning needs.

## What anyone on your network can do

- **See the pages.** There is no login on the dashboard, power, Wi-Fi, SmokePing or Grafana pages. They show what is in
  your house and when it is on.
- **Press the buttons on the lights page.** A web site you visit cannot. That needs a header browsers do not let other
  sites send, and home-noc's pages refuse requests for a host name they do not know, so a site cannot get in by pointing
  its own name at your monitor either. SmokePing and Grafana do not make that second check.
- **Read telnet and SNMP** if they can see the traffic. Both are plain text. Put the management addresses on a network of
  their own.

Do not forward any of these ports to the internet. Use a VPN.

## Data that is more sensitive than it looks

| Data | Why |
|---|---|
| The Wi-Fi survey | The names and addresses of your neighbours' access points locate your house to within metres, using public databases |
| The inventory, the leases, the map | Names of people and devices, and MAC addresses |
| `wake`, `lights_out`, `presence`, the lights' log | When you sleep and when you are out |
| Power load over time | The same, less precisely |
| Traffic per device | Who is awake. Destinations are deliberately never recorded: that would be a browsing history |
| Configuration backups | Everything above, VPN peers and firewall holes |

## Backups

Passwords, keys, SNMP communities and private keys are replaced with `<redacted>`. This works by recognising how each kind
of file writes them, so it will miss what it does not recognise: a password inside a script on the router, for one. Treat it
as a safety net under a **private** repository.

The UniFi backup cannot be redacted. It is stored beside the repository, readable only by its owner, and git ignores it.

## Keeping your house out of a public fork

`inventory.toml` is in `.gitignore`. For everything else there is a scanner:

```sh
python3 tools/pii_scan.py              # the files
python3 tools/pii_scan.py --history    # every commit, message, author and tag too
```

It knows which addresses are reserved for documentation and reports any other. It also refuses pictures with metadata, and
commits whose time zone says where you live. It cannot know your street or your Wi-Fi's name. Write those, one per line,
in `~/.config/home-noc/denylist.txt`, and make it run before every push:

```sh
ln -s ../../tools/pre-push .git/hooks/pre-push
```

It reports the place and the rule, never the text, so its output is safe to show. It cannot read what is *in* a picture.
Look at those yourself.

## Reporting a problem

Please use GitHub's private vulnerability reporting on this repository rather than an issue.
