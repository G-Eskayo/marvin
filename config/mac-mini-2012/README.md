# mac-mini-2012: rebuild runbook

MARVIN's third node: a 2012 Mac Mini (Macmini6,2, i7-3615QM, 16 GB, 224 GB SSD) running Kali Linux. Design: ADR 0069
and `CONTEXT.md` "Third node". Every file the box needs outside the repos is in this folder.

## 1. Install (at the box)
- Kali installer USB. Hold **Alt/Option** at power-on → EFI Boot → Graphical install.
- Hostname `mac-mini-2012`, user `marvin`. Ethernet (the Broadcom Wi-Fi needs non-free firmware: answer **No**).
- Guided, entire disk, all files in one partition. **Change `/` from ext4 to btrfs** before writing.
- Default software (Xfce + default tools: Burp Suite and Wireshark included).
- After first boot: `sudo systemctl enable --now ssh`, install Tailscale, `sudo tailscale up --hostname=mac-mini-2012`.

## 2. Access (from a Mac)
- `ssh-copy-id marvin@<tailscale ip>`; add `Host mac-mini-2012 / User marvin` to `~/.ssh/config` on **both** Macs.
- Sudo: setup used a temporary `NOPASSWD: ALL` rule, since removed. Unattended root is now only `/etc/sudoers.d/90-marvin`: two exact `cat`s of the root-only DMI files `product_uuid` and `product_serial`. No wildcards: `snapper create *` would allow `--command`, and nothing under `~/.agents` (fed from GitHub) may run as root. Anything else takes Gil's password. Caveat: the `libvirt` group (needed by vm_run) is near-root; per-user (session) libvirt would remove that.
- Read-only access: a GitHub **read-only deploy key** (`~/.ssh/marvin_agents_ro`, alias `github-agents-ro`) and a
  key on the M4 Mini locked by `~/.ssh/marvin-claude-pull-only.sh` to fetching `~/.claude-sync.git` (alias
  `mini-claude-ro`). Neither can push.

## 3. Box software
- `apt install btrfs-progs snapper grub-btrfs inotify-tools qemu-system-x86 libvirt-daemon-system virtinst virt-manager
  libguestfs-tools cloud-image-utils nodejs npm jq`; GitHub CLI from cli.github.com's apt repo (the host itself never signs in to GitHub: section 9).
- Snapshots: snapper on the flat `@.snapshots` subvolume, timeline off, NUMBER_LIMIT=10; `grub-btrfs.path`.
- VM disks on subvolume `@var@lib@libvirt@images` (nodatacow).
- Claude Code native installer; sign in once with the subscription (`~/.claude/.credentials.json`).
- `uv`, then `uv venv --python 3.11 ~/.agents/venv` and the Macs' `pip freeze` minus `mlx*` (Apple-only).
- The test harness, declared in `~/.agents/requirements-test.txt` (the venv has no pip):
  `uv pip install --python ~/.agents/venv/bin/python -r ~/.agents/requirements-test.txt`. Re-run it when that file changes.
- `marvin-do` (this folder) → `~/.local/bin/`: mirrors steps into the on-screen activity window.
- Box trial tools (#932), no sudo: `rg` from Kali's own repo without installing the package
  (`apt-get download ripgrep && dpkg-deb -x ripgrep_*.deb x && install -m 755 x/usr/bin/rg ~/.local/bin/`), and
  `uv tool install graphifyy==<the Macs' version>`; then `cd ~/.agents && graphify update .` once (~90 s; git-ignored).
  The retrieval questions are never stored here: `lib/box_trial.py retrieval` hands them in on stdin per run.

## 4. Repos (pull-only)
- `git clone github-agents-ro:G-Eskayo/marvin.git ~/.agents`
- `~/.claude`: `git init`, remote `mini-claude-ro:/Users/gileskayo/.claude-sync.git`, `checkout -f -B main origin/main`
  (keeps the untracked `.credentials.json`).
- `marvin-mirror.service` + `.timer` → `~/.config/systemd/user/`; `sudo loginctl enable-linger marvin`;
  `systemctl --user enable --now marvin-mirror.timer`.

## 5. Whonix
- Whonix-LXQt libvirt image, signature checked against key `916B 8D99 C38E AF5E 8ADC 7A2A 8D66 066A 2EEA CCDA`.
- Its XML uses `<disk type="volume">`, which Kali's AppArmor helper can't resolve (silent denial): redefine both VMs
  with `<disk type="file">` pointing at `/var/lib/libvirt/images/Whonix-*.qcow2`.

## 6. Disposable VMs (`lib/vm_run.py`)
- Keys: `ssh-keygen -t ed25519 -f ~/.ssh/marvin_vm` and `-f ~/.ssh/marvin_quarantine` (separate on purpose).
- `sudo bash build-golden.sh marvin-test` and `sudo bash build-golden.sh quarantine`.
- `sudo install -d -o marvin -g libvirt-qemu -m 2775 /var/lib/libvirt/images/runs`
- libvirt `default` network (autostart) for marvin-test; `virsh net-define marvin-isolated.xml` (no `<forward>`) for
  quarantine, plus `quarantine.nft` loaded by `marvin-quarantine-fw.service` (DHCP/DNS only to the host).
- VMs need a video device: with `--graphics none` Debian's GRUB reset-loops under this libvirt.
- Ticket builds (marvin #949) run in `marvin-build` VMs. Its golden image is built by the box's user, no sudo:
  `bash ~/.agents/config/mac-mini-2012/build-builder-image.sh` (~20 min). It boots a throwaway copy of `marvin-test`, runs
  `builder/provision.sh` (Node, npm, corepack/pnpm, git, rg, gh, Claude Code pinned to the Macs' version, the MARVIN
  venv from `builder/requirements.txt` with CPU torch), refuses to freeze if any credential file is in it, then
  flattens it read-only into `/var/lib/libvirt/images/runs/golden/marvin-build.qcow2` (`golden/` is root's). Rebuild it
  when the Claude Code pin, Node, the venv or the Android tools change. `vm_run.py sweep` removes run VMs and disks a crashed run left.

## 6a. Android builds for Seal Speak (marvin#1786)
- **The box (measured 2026-12-22):** Intel Core i7-3615QM (4 cores, 8 threads, VT-x), 16 GB RAM, one 212 GB disk
  (42 GB free), Kali rolling. `/dev/kvm` is there and nested virtualisation is on (`kvm_intel nested=Y`), and
  `vm_run` starts VMs with `--cpu host-passthrough`, so a build VM can use KVM itself.
- **What the image has:** Java 21 (Debian 13 has no 17; the Macs use 21; the Android Gradle plugin needs 17 or
  newer), the Android SDK in `/opt/android-sdk` from Google's repository (cmdline-tools checked against the SHA-1 in
  Google's index, platform-tools, platform 36, build-tools 36.1.0), and `/etc/profile.d/android.sh`. Building the
  image also builds and unit-tests a minimal app (`builder/android-hello`, Gradle checked by SHA-256) and refuses to
  freeze if that fails; nothing from that build stays in the image.
- **No emulator by default.** A system image adds about 1.5 GB to every build VM's disk and no verify step uses one
  yet. KVM is available (above), so `ANDROID_EMULATOR=1 bash build-builder-image.sh` installs it when a ticket
  needs instrumented tests; it refuses if the VM has no `/dev/kvm`. RAM: a build VM takes 6 GB of the 16, and
  3 GB stays free for the box (`config/dispatch.json` box_builds); an emulator inside that VM would need the VM
  raised to about 8 GB, which leaves room for one box build at a time, not two.
- **Room:** `build-builder-image.sh` refuses to start with under 30 GB free (`MIN_FREE_GB` overrides); inside the
  VM, provisioning refuses to add the Android tools with under 4 GB free on its disk.
- **Which tickets:** a project opts in with `"linux_ok": "labelled"` in its profile: only its tickets labelled
  `linux-ok` go to the box, never on the text scan (Seal Speak's iPhone tickets don't use the Mac words it looks
  for). The project's profile reaches the VM from the Mac (the VM has no private instance), with its `box` section
  in place of the Macs' verify and setup: for Seal Speak, a Gradle build and unit tests of `Android/`.

## 7. Register (only after work tags are on main)
Add to `~/.claude/marvin-network.json` on a Mac:
`"mac-mini-2012": {"tailscale_hostname": "mac-mini-2012", "os": "linux", "pull_only": true, "kind": "desktop", "accepts": ["security",
"quarantine", "test", "bench"], "hardware_uuid": "<from machine_profile on the box>"}` and give the Macs'
entries `"os": "macos", "pull_only": false` (though the Mac defaults if omitted).

## 8. Dashboard and live wallpaper
- `cd ~/.agents/dashboard && npm ci` (npm 12 runs only the install scripts named in `package.json`'s `allowScripts`:
  Electron and esbuild). Electron needs no extra system packages on Kali.
- Autostart at login: copy `marvin-dashboard.desktop` and `marvin-desktoplive.desktop` to `~/.config/autostart/`.
  `marvin-dashboard.sh` rebuilds before opening; `marvin-desktoplive.sh` runs `brain-map/desktop-live-linux/main.js`.
- The wallpaper is the Linux twin of `brain-map/DesktopLive` (same page, same hooks and timers). It must NOT use
  Electron's `type: 'desktop'`: on X11 that makes an unmanaged window drawn over everything. It sets
  `_NET_WM_WINDOW_TYPE_DESKTOP` with `xprop` before the window maps, so Xfwm keeps it behind every window.
- **Off while jobs run** (#931): `lib/job_hooks.py`, called by every dispatched job's wrapper at start and from its EXIT
  trap, stops the wallpaper at the first job and starts it again (same X session variables) after the last. A
  wallpaper that wasn't running when the job began stays off. Events: `~/.claude/logs/box-display.jsonl`.

## 9. Mac data on the box (observer key)
- The box reads from the Macs only through `marvin-observer.sh`, a forced command that matches the request against a
  fixed list and runs its own copy of the command (never the requested text). Keep it in step with the callers:
  `lib/tests/test_observer_allowlist.py` fails if a caller sends something not on the list.
- On each Mac: `restrict,command="$HOME/.agents/config/mac-mini-2012/marvin-observer.sh" <box's marvin_observer.pub>`
  in `~/.ssh/authorized_keys`. On the box, `~/.ssh/config` maps each Mac's Tailscale name to `User gileskayo`,
  `IdentityFile ~/.ssh/marvin_observer`, `IdentitiesOnly yes`.
- Health: `marvin-observer-feed.timer` copies the M4 Mini's `health-status.json` every 2 minutes (it covers all three
  machines) for the dashboard. The box's own health sweep (section 10) writes `health-status.local.json` beside it.
- GitHub on the box (marvin#954): **no GitHub credential at all, and none is wanted.** The same timer copies the Mini's
  `github-feed.json` (each registered repo's open PRs and board, written by the Mini's webhook server on GitHub's own
  change pings). The dashboard reads the MR list and boards from it and says "Read from the Mini, N min ago" or "The
  Mini isn't answering". Everything else that would need GitHub is refused in plain words by the gate (`bin/gh`), which
  never runs gh on a pull-only node unless a run hands in its own token. Never `gh auth login` here: if the MR list is
  stale, the fix is on the Mini (its webhook server, `~/.claude/logs/github-feed.json`), not on the box.

## 10. Scheduled jobs (marvin#911)
- One definition per job in `config/jobs/<name>.json`; `lib/job_units.py` renders it as a launchd plist on the Macs
  and as `marvin-<name>.service` + `.timer` (systemd user units) here, with the same command, schedule and logs.
  Never hand-edit the units in `~/.config/systemd/user/`: change the definition and reinstall.
- Install: `~/.agents/venv/bin/python ~/.agents/lib/job_units.py install health-check cleanup-sweep usage-scan`
  (needs linger, section 4). Re-running is a no-op when nothing changed. Check: `systemctl --user list-timers`,
  `journalctl --user -u marvin-<name>.service`, and `~/.claude/logs/<name>.log` / `<name>-error.log`.
- What they do here: the health sweep writes `health-status.local.json`; usage-scan writes `token-usage.json`; the
  cleanup sweep runs only its local, lossless steps. This is a pull-only node (`machine_profile.pull_only()`: its
  registry entry doesn't accept `general` work), so the sweep never releases claims, pushes backups or rewrites
  `~/.claude/suggestions.md`, and its log says so. With no GitHub token, anything it would need GitHub for is kept.

## 11. WezTerm (marvin#1070)

The box runs WezTerm to show helper tabs, launched by `helper-tab` over SSH from the Macs. The terminal runs in Xfce's
X session and needs access to `DISPLAY` and related variables. What works:

- **Install**: WezTerm AppImage (from `github.com/wez/wezterm/releases`), not the Kali apt package:
  `~/.local/bin/wezterm` or `~/.local/opt/wezterm/wezterm` with a symlink from `~/.local/bin/wezterm` to the AppImage.
  The AppImage is extracted in place (`--appimage-extract`) to avoid permission issues under home filesystems.
- **Config**: `~/.config/wezterm/wezterm.lua` loads marvin's look from `~/.agents/config/wezterm/marvin.lua`. Use
  `helper-tab --install-wezterm` to add the require line to an existing config, or start with:
  ```lua
  local wezterm = require 'wezterm'
  local config = wezterm.config_builder()
  package.path = package.path .. ';' .. os.getenv('HOME') .. '/.agents/config/wezterm/?.lua'
  pcall(function() require('marvin').apply(config) end)
  return config
  ```
- **PATH**: `~/.zshenv` or `~/.bashrc` must have `export PATH="$HOME/.local/bin:$PATH"` before any other additions, so
  helpers find wezterm when run over SSH (launchd and systemd both run jobs with a bare PATH; the shell's additions
  don't apply).
- **Desktop entry**: app-menu launchers like `rofi` find WezTerm via `~/.local/share/applications/wezterm.desktop`.
  Copy the one from the WezTerm AppImage, or create:
  ```ini
  [Desktop Entry]
  Type=Application
  Name=WezTerm
  Exec=sh -c 'exec "$HOME/.local/bin/wezterm" start'
  Icon=wezterm
  Categories=Utility;TerminalEmulator
  ```
- **SSH helpers** (`helper-tab` over SSH): on Linux, the helper discovers `DISPLAY` and related variables by reading
  `/proc/<pid>/environ` of the first running `xfce4-session` process. This env is passed to the new WezTerm GUI, so
  it appears on the box's display. If no session process is found, the helper fails with a clear message and exit code 4.
