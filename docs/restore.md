# Restoring

A backup is worth what its restore is worth. This says how to put each device back, and how sure these steps are.

| Device | Rehearsed |
|---|---|
| MikroTik router | yes, onto a blank RouterOS 7.20 virtual machine. The export of the new router was identical to the old one's. |
| The monitor | the module boots in a virtual machine in CI. The backup of `configuration.nix` is a plain copy. |
| TP-Link switch | **no** |
| UniFi controller | **no** |

## First, find the version you want

```sh
cd ~/home-noc-backups                          # /var/lib/home-noc/home-noc-backups on the monitor
git log --oneline -- gateway                   # every time the router's configuration changed
git show HEAD~2:gateway/export.rsc > export.rsc
grep -n '<redacted>' export.rsc                # what you have to fill in yourself
```

Often you want one line back and not the whole device. `git diff HEAD~1 -- gateway` shows what the last change was.

## MikroTik router

**What an export does not contain**, whatever tool made it:

- users, their passwords and their SSH keys;
- passwords and secrets: PPP, Wi-Fi, IPsec, RADIUS. The entries come back, silently, with an empty password;
- WireGuard private keys. The interface comes back with a *new* key, so every peer needs the new public key;
- certificates, and files on the router.

Keep those in a password manager. For the same router, a binary `/system backup save` with a password keeps them all, but
it only suits the same model.

**Have another way in.** Connect a cable and WinBox (by MAC address) or a serial console. If the import stops early, the
router may have no address.

1. Open `export.rsc`. Fill in or delete the lines with `<redacted>`. On a different model, fix the port names.
2. Copy it over and look for mistakes without changing anything:

   ```sh
   scp export.rsc admin@192.0.2.1:
   ssh admin@192.0.2.1 '/import file-name=export.rsc verbose=yes dry-run'
   ```

   This only checks the syntax.
3. Wipe the router and run the file as it starts:

   ```routeros
   /system reset-configuration no-defaults=yes keep-users=yes skip-backup=yes run-after-reset=export.rsc
   ```

4. Look for errors. **An import stops at the first line that fails and leaves the rest out**, and the only sign is in the
   log:

   ```routeros
   /log print where topics~"error"
   ```

   Both of these happened in the rehearsal:

   | Message | Why | Do |
   |---|---|---|
   | `dhcp-client on that interface already exists` | A virtual router makes one even with `no-defaults=yes` | Put `/ip dhcp-client remove [find]` at the top of the file |
   | `/user group` already exists | `keep-users` keeps groups too, and an earlier try had made it | Delete the `/user group` lines from the file |

   Fix the file and start again from step 2.
5. Make the users again ([install.md](install.md#mikrotik-router)), then let the tools tell you what is left:

   ```sh
   noc check
   noc backup gateway
   git -C ~/home-noc-backups show --stat          # nothing new means the router is what it was
   ```

### Changing a router without needing any of this

Press Ctrl-X in the RouterOS terminal for *safe mode* before a risky change. If the change cuts you off, the router undoes
it when the session times out. Leave safe mode with Ctrl-X again to keep the change, and run `noc check` first.

## TP-Link switch

Not rehearsed. `core-switch/running-config.txt` is what `show running-config` prints. In a new switch's telnet session
that means `enable`, `configure`, and then the lines you need, usually the VLANs and ports, followed by
`copy running-config startup-config`.

Do not paste the user lines: their passwords are gone from the file, and a wrong one locks you out. Paste the management
address last, because the session drops when it changes. If you want a file that the switch's web page can restore as a
whole, use its *Config Backup* page as well.

## UniFi controller

Not rehearsed. The files are in `blobs/wifi-controller/`, the ten newest. Install the same or a newer version of the
Network application and choose *Restore from backup* in the first-run wizard, or in the settings under backups. Access
points that kept their settings find the controller again if it has the same address.

These files hold every secret the controller knows and cannot be redacted, so git ignores them. Copy them somewhere safe
yourself: `push = true` does not include them.

## The monitor

1. Install NixOS 26.11 on a new card or disk.
2. Copy in your flake, `configuration.nix` and `inventory.toml`. If you only have the backup, `configuration.nix` is in
   `mon/etc/nixos/`. Add your other files to `backup_files` in the inventory before you need them.
3. Put back `/etc/home-noc.env` and the SSH key ([install.md](install.md#the-monitor)), then:

   ```sh
   sudo nixos-rebuild switch --flake /etc/nixos#mon
   ```

History does not come back this way: the power log, the Wi-Fi survey, SmokePing and Prometheus data are in `/var/lib`. If
you care about them, back that up too.

To undo a change instead, `sudo nixos-rebuild switch --rollback` goes back to the previous system.
