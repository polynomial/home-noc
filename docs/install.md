# Installing

The addresses here are the ones in [examples/inventory.toml](../examples/inventory.toml). Use your own.

- [The devices](#the-devices)
- [The command line](#the-command-line)
- [The monitor](#the-monitor)
- [Checking that it works](#checking-that-it-works)

## The devices

Make one SSH key for this and nothing else:

```sh
ssh-keygen -t ed25519 -N '' -C home-noc -f ~/.ssh/home-noc
```

### MikroTik router

RouterOS 7.13 or later. Log in as an administrator and make a user that can log in over SSH and read, and nothing more:

```routeros
/user group add name=noc policy=ssh,read
/user add name=noc group=noc password=SOME-LONG-RANDOM-PASSWORD
/user ssh-keys add user=noc key="ssh-ed25519 AAAA... home-noc"
```

Nobody needs that password again. Without the `sensitive` policy, RouterOS leaves passwords and keys out of the exports.
Every command here was checked with exactly this user, on RouterOS 7.20 in a virtual machine.

For traffic graphs, let the monitor, and only the monitor, read SNMP:

```routeros
/snmp community set [find default=yes] addresses=10.20.0.10/32
/snmp set enabled=yes
```

For the web pages to have a name:

```routeros
/ip dns static add name=mon.local address=10.20.0.10
```

Some systems look `.local` names up by multicast and never ask the router. If `mon.local` does not open on one of yours,
use a name such as `mon.home.arpa` here and in `services.home-noc.hostName`.

### TP-Link JetStream switches

In the switch's web page, turn on Telnet under *Security > Access Security*. For traffic graphs, turn on SNMP and add a
read-only community under *Maintenance > SNMP*. Put the password in a file that only you can read, and point
`password_file` at it:

```sh
install -m 600 /dev/null ~/.config/home-noc/switch.pass && $EDITOR ~/.config/home-noc/switch.pass
```

### UniFi console

Turn on SSH in the console's settings and add the public key. In the Network application, turn on *Auto Backup*: this
collects the newest automatic backup, it does not make one.

## The command line

| With | Do |
|---|---|
| Nix | `nix profile add github:polynomial/home-noc` |
| pipx | `pipx install git+https://github.com/polynomial/home-noc` |
| neither | clone the repository and run `python3 -m homenoc` in it |

It needs `ssh`, `ping` and, for backups, `git`. The inventory is looked for in `--inventory`, `$NOC_INVENTORY`,
`./inventory.toml` and `~/.config/home-noc/inventory.toml`, in that order.

```sh
noc status              # who answers
noc ports               # speed and errors on each router port
noc leases --missing    # who is here that you have not written down
noc whereis printer     # name, IP or MAC
noc map                 # writes network.svg
noc backup              # everything, into [backup] dir
noc backup gateway      # one device
noc backup --max-age 3  # nothing new; fail if any backup is older than 3 days
noc check               # exit status 1 if something is wrong
```

The first time `noc` connects to a device it remembers the device's SSH key. If the key ever changes, it refuses.

## The monitor

Any machine that runs NixOS 26.11 and stays on. A Raspberry Pi 4 is enough. Put its state on an SSD if you turn on
`metrics` or `latency`: both write all day, and SD cards wear out.

`/etc/nixos/flake.nix`, next to your `configuration.nix` and `inventory.toml`. (The backup service cannot read home
directories, so keep these files in `/etc/nixos` if you want them backed up.)

```nix
{
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
  inputs.home-noc.url = "github:polynomial/home-noc";
  outputs = { nixpkgs, home-noc, ... }: {
    nixosConfigurations.mon = nixpkgs.lib.nixosSystem {
      system = "aarch64-linux";        # or x86_64-linux
      modules = [
        ./configuration.nix            # what this machine already has
        home-noc.nixosModules.default
        {
          services.home-noc = {
            enable = true;
            inventory = ./inventory.toml;
            environmentFile = "/etc/home-noc.env";      # NOC_SWITCH_PASSWORD=...
            openFirewall = true;
            backup.enable = true;
            latency.enable = true;
            metrics.enable = true;
            ups.enable = true;
            wifiSurvey.enable = true;
            lights.enable = true;
          };
        }
      ];
    };
  };
}
```

The inventory is copied to the Nix store, which every user on the machine can read. That is why `noc` refuses an
inventory with a password in it.

Before the first rebuild, make the file for the switch password. If you have no switches, leave out `environmentFile`.

```sh
sudo install -m 600 /dev/null /etc/home-noc.env
sudo $EDITOR /etc/home-noc.env          # NOC_SWITCH_PASSWORD=...
sudo nixos-rebuild switch --flake /etc/nixos#mon
```

Then give the service its own copy of the SSH key. It runs as the user `home-noc`, whose home is `/var/lib/home-noc`:

```sh
sudo install -d -m 700 -o home-noc -g home-noc /var/lib/home-noc/.ssh
sudo install -m 600 -o home-noc -g home-noc ~/.ssh/home-noc /var/lib/home-noc/.ssh/home-noc
sudo systemctl start noc-backup && journalctl -u noc-backup -n 20
```

The backups are in `/var/lib/home-noc/home-noc-backups`. A backup that lives only on the monitor dies with it, so give
the repository a private remote, let the same key write to it, and set `push = true` in the inventory:

```sh
sudo -u home-noc git -C /var/lib/home-noc/home-noc-backups config core.sshCommand "ssh -i /var/lib/home-noc/.ssh/home-noc"
sudo -u home-noc git -C /var/lib/home-noc/home-noc-backups remote add origin git@example.com:you/backups.git
sudo -u home-noc git -C /var/lib/home-noc/home-noc-backups push -u origin main
```

### Options

| Option | Default | |
|---|---|---|
| `inventory` | | the file |
| `hostName` | `mon.local` | name of the web pages; they also answer to the address and to names without a dot |
| `openFirewall` | `false` | open port 80, and those of SmokePing and Grafana |
| `environmentFile` | none | secrets the inventory refers to by `password_env` |
| `dashboard.enable` | `true` | |
| `backup.enable`, `.schedule` | `false`, `daily` | |
| `latency.enable`, `.port` | `false`, 8081 | SmokePing |
| `metrics.enable`, `.port`, `.retention`, `.snmpCommunity` | `false`, 3000, `30d`, `public` | Prometheus and Grafana |
| `ups.enable`, `.driver`, `.port`, `.directives`, `.killPower` | `false`, `usbhid-ups`, `auto`, none, `false` | [see below](#a-ups) |
| `wifiSurvey.enable`, `.interface` | `false`, the first one | needs a Wi-Fi card that can scan |
| `lights.enable` | `false` | [lights.md](lights.md) |

### A UPS

Plug its USB cable into the monitor. `usbhid-ups` covers most models; [NUT's list](https://networkupstools.org/stable-hcl.html)
says which driver yours wants.

When the battery runs low the monitor shuts itself down. What happens next depends on `killPower`:

- **Off (the default).** The UPS keeps feeding its outlets until it is empty. If the mains comes back before that, the
  monitor never loses power, so nothing tells it to start again. You have to press the button, or pull the plug.
- **On.** After shutting down, the monitor tells the UPS to cut its outlets and switch them back on with the mains, so
  everything starts by itself. This also cuts whatever *else* is on the battery outlets, such as a NAS that is still
  writing. Turn it on only when you know what is plugged in there.

### Grafana

Anyone on your network can look. To change things, log in as `admin`. The password is made up on the first start:

```sh
sudo cat /var/lib/grafana/admin_password
```

## Checking that it works

```sh
noc check
systemctl --failed
curl -fsS http://mon.local/api/overview | head -c 200
```

Then pull a plug on purpose. Unplug something that is in the inventory and see it turn red; with a UPS, switch off the
socket it is plugged into for ten seconds and look at the power page. A monitor that has never shown you a failure has
not been tested.
