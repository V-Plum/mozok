# Mozok

**English** · [Українська](README.uk.md)

Mozok ("brain" in Ukrainian) is a desktop app that looks after a smart home built on
[Home Assistant](https://www.home-assistant.io/). It watches the home and the machine it runs on, fixes the usual
failures by itself, and gives you — and the AI agents you choose to let in — one place to see what is going on and
to act.

It is for people who already run Home Assistant at home and are tired of being its on-call engineer. It does not
replace Home Assistant or its dashboards: it sits beside it and takes care of the upkeep.

> Early version (0.2). Windows 11, 64-bit; Windows 10 (1809 or later) should work but is less tested. The interface
> is in Ukrainian and English.

![Overview: the state of the home, energy, this computer](docs/screens/overview-dark-en.png)

![Updates: what is waiting and release notes](docs/screens/updates-dark-en.png)

![Agents: a conversation, and requests that wait for the owner's permission](docs/screens/agents-dark-en.png)

![Backups: how fresh each copy is](docs/screens/backups-dark-en.png)

![Setup: the first-run wizard](docs/screens/setup-dark-en.png)

The screenshots show a made-up home from the demo mode (see [Try it without Home Assistant](#try-it-without-home-assistant)).

## What it does

- **Overview.** One screen with the state of the home: Home Assistant, its integrations, Zigbee and Thread, the
  network, backups, disk space. Problems are named in plain words, with the root cause first.
- **Watchdog.** Checks run all the time. A problem has to last before you are told; you get one message when it
  appears and one when it is gone — in Telegram, or, if you have not set Telegram up, as a notification inside
  Home Assistant. Typical failures are repaired automatically and written to the journal.
- **Updates under supervision.** Home Assistant Core, OS, add-ons and integrations are updated one at a time:
  snapshot of the state, quiet window, update, wait, compare, report. If Home Assistant needs a restart afterwards,
  Mozok says so. An agent can read the release notes for you and say what is risky and what is worth it.
- **Backups.** Mirror, archive, or [restic](https://restic.net/) with history — to a folder or a network share;
  archives also over SSH. Guards against filling the disk, restore of a folder or a file from the window, and a
  monthly check that files really come back from each copy.
- **Scheduled jobs.** A replacement for a pile of Task Scheduler entries: schedule, pause, log, catch-up after the
  PC was off, no flashing console windows.
- **Network.** Routers, access points and clients (UniFi; Asus and TP-Link Archer, Deco and Omada read-only and
  experimental, not yet tried on real routers; others can be added as plugins), devices that keep
  dropping off.
- **Agents.** Chats and terminals for AI agents inside the app, running through the official Claude Code CLI under
  your own subscription — agents need no API key. Agents get tools over MCP: read the state, the journal and
  Home Assistant, and ask to act, or to look: a camera frame, a dashboard, the Mozok window — each only if you allow it. You can also call an agent by voice or a hotkey.
- **You stay in charge.** Every change an agent wants to make in Home Assistant is a request that you see and
  decide — once, or "always allow" for that action. Harmless actions inside Mozok (running a check, un-muting
  notifications) run without asking. Locks, gates, valves and alarms are closed to agents entirely, and so is
  everything you mark as dangerous. Every action lands in a journal: who, what, with what result.
- **From other devices at home.** Optional access from a phone or another PC on your home network, paired with a
  one-time code; agents on other computers can connect over MCP with a token. On a phone Mozok can sit on the home
  screen and send notifications without Telegram (needs the Mozok certificate added to the phone).
- **Inside Home Assistant.** An integration shows there whether Mozok is alive, how many problems it sees, and lets
  Mozok answer as a voice assistant — see [integrations/home-assistant](integrations/home-assistant/README.md).
- **Plugins.** Your own checks, actions and jobs in a few lines of YAML or Python — see [docs/PLUGINS.md](docs/PLUGINS.md)
  (in Ukrainian).

## Requirements

For Linux (a server on Ubuntu or Debian, a desktop on Ubuntu; releases after 0.4.1) see [docs/LINUX.md](docs/LINUX.md). On Windows:

- Windows 11 (or Windows 10 1809+), 64-bit. No administrator rights and no separate Python are needed: the
  installer carries its own. On Windows 10 the installer downloads Microsoft WebView2 if it is missing.
- Home Assistant reachable from this PC on your home network. If you do not have one yet, the setup wizard can
  create a Home Assistant OS virtual machine in VMware Workstation.
- For agents (optional): [Claude Code](https://claude.com/claude-code) or [Codex](https://developers.openai.com/codex/cli)
  installed and signed in with your own subscription.
- For backups with history (optional): [restic](https://restic.net/) — `winget install restic.restic`.

## Install

1. Download `Mozok_<version>_x64-setup.exe` from the [latest release](https://github.com/V-Plum/mozok/releases/latest).
2. Run it. The installer is not signed with a purchased certificate, so Windows SmartScreen will warn about an
   unknown publisher: choose **More info → Run anyway** (Edge may first ask whether to keep the download). To make
   sure the file is the published one, compare `Get-FileHash <file>` in PowerShell with the SHA-256 GitHub shows next
   to it on the release page. With Smart App Control on, Windows 11 blocks such programs without offering a choice.
   If you would rather not trust a binary, build it yourself (below) — that is why the source is public.
3. Mozok installs for the current user (`%LOCALAPPDATA%\Mozok`), adds a Start menu shortcut and starts. It lives in
   the system tray; closing the window does not stop it. To quit, right-click the tray icon.

Updates: the app checks for a new release at start and once a day, and you decide when to install (automatic
install is an option, off by default). Every update is signed with the project's own key and the signature is
verified before anything is installed. Your data and settings live apart from the program
(`%LOCALAPPDATA%\MozokData`) and are not touched by updates.

**Uninstall.** Windows Settings → Apps → Mozok. Then remove what the uninstaller leaves: the scheduled task
(`schtasks /delete /tn Mozok /f`), the data folder `%LOCALAPPDATA%\MozokData` (settings, journal, logs in `logs\`),
the file `%LOCALAPPDATA%\Mozok\shell.json` (this computer's role; tick "Delete the application data" and the uninstaller removes it),
and in Home Assistant the automation "Mozok: heartbeat" (the entity `sensor.mozok_state` disappears by itself after
Home Assistant restarts).

## First setup

The **Setup** page opens by itself until Home Assistant is connected, and is always available from Settings.

1. **Agent.** If Claude Code or Codex is installed and signed in, an agent walks you through the rest in a chat
   beside the wizard; one of the two is enough, and the wizard can install it and open its sign-in. This is the one step
   that cannot be marked as skipped, but the other steps do not need it.
2. **Home Assistant.** Mozok finds it on your network and opens its own sign-in page in the browser: sign in as an
   administrator and allow access. Or paste a long-lived access token (Home Assistant → your profile → Security).
   The access is kept in Windows Credential Manager; the app never shows it.
3. **Virtual machine** (optional). If Home Assistant runs in VMware Workstation on this PC, Mozok can watch the
   machine itself — or create one with the official Home Assistant OS image.
4. **What is dangerous to switch.** Mozok suggests gate relays, pumps, locks and the like; tick what agents must
   never touch. Only you can change this list.
5. **Heartbeat.** Home Assistant will warn you if Mozok itself stops working.
6. **Start with Windows.**
7. **Notifications in Telegram** (optional): your own bot and a chat or channel for problems at home. Without it
   they appear in Home Assistant's own notification panel, and a failure of Home Assistant itself cannot be
   reported.
8. **Assistant in Telegram** (optional): talk to your home from the phone. With Codex
   nothing else is needed; with Claude Code it also needs Bun, which the wizard offers to install.

**Moving to another computer.** Settings → Move to another computer saves one file under a password: connections with
their keys, backups, jobs, errands, permissions and plugins. On the new computer open it at the top of the Setup page
before connecting anything. Jobs, backups and errands arrive paused and plugins switched off, so the two computers do
not do the same work twice. Without the password the file is of no use, and Mozok does not keep the password.

Each step is marked done only when the app has verified it, so an interrupted setup continues from where things
really stand.

## Security: what to expect, honestly

- **Local by default.** The core listens on `127.0.0.1` only and requires a token that the window reads from your
  user profile. There is no cloud service of ours and no telemetry. The app contacts the internet only for: GitHub
  (its own updates), Telegram (if you set it up), the notification service of the phone's browser (Google, Apple, Mozilla or Microsoft, if
  you turn notifications on there; the text is encrypted), your agent's provider (Claude Code or Codex), a speech service if you
  choose a cloud one for voice (Google or OpenAI — the recording goes there), and one-time downloads you start
  yourself (the Home Assistant OS image, the Whisper model, the Claude Code, Codex and Bun installers).
- **Home network access is off by default.** When you turn it on, the app opens a second port for devices on your
  LAN. Each device is paired with a one-time code, and you choose its level when you issue the code: **view**
  (state only), **actions** (also runs actions and updates, approves agents' requests one at a time; setting up backups, "always allow" and lifting
  protection from agents stay with the full level) or **full** — the latter
  includes agents' conversations and terminals, **that is, a command line on this PC**, so give it only to your
  own devices. Home Assistant has a level of its own, **questions**: the state, and questions to an agent that has no
  commands and no files and asks about every action in the window. A new install offers view; you can change a device's level or revoke it in Settings at any time.
  The connection is encrypted with a certificate Mozok makes for your installation. Mozok on another PC remembers it
  when you connect; a browser warns until you add the certificate to the device (Settings shows how). Installations that
  used network access before encryption was added also keep accepting plain HTTP, which anyone on the network can
  eavesdrop on; you can turn that off in Settings. Windows Firewall may ask you to allow the
  port; Mozok does not open it for you. **Never forward this port to the internet** — use a VPN from outside.
- **Agents run as you.** An agent started from Mozok is a process under your Windows user. Approvals, the protected
  device list and an owner key for changes in Mozok itself are guard rails against mistakes and prompt injection —
  not a sandbox against a hostile program on your PC. Details and known limits: section 12 of
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Physically dangerous devices.** Locks, covers (gates, garage doors, shutters), valves, alarm panels and sirens
  are closed to agents always, and are never in the app's own action list. A gate or a pump wired as an ordinary
  switch looks like any other switch: such devices are protected only if you tick them in "What is dangerous to
  switch". Device firmware is never updated from Mozok.
- **Secrets.** The Home Assistant token, Telegram bot tokens, router and speech keys are kept in Windows Credential
  Manager; the API answers only "set / not set". The app's own access tokens are files in your profile. Backups
  are not protected from whoever can read their destination: mirror and archive are plain copies, and the restic
  password file lies beside the repository.
- **Not signed by a certificate authority.** Releases are built by GitHub Actions from this repository and signed
  with the project's update key, but Windows does not know the publisher.
- **It is young software.** Keep your own Home Assistant backups. If something looks wrong, the journal shows what
  Mozok did.

Found a security problem? [Report it privately](https://github.com/V-Plum/mozok/security/advisories/new): only the maintainer sees the report. You need a GitHub account.
Please do not describe the problem in an open issue.

## Build from source

You need Rust, [Bun](https://bun.sh/) and Python 3.13 (exactly this version).

```
python -m pip install --no-deps --only-binary=":all:" -r core/requirements.lock
cd app
bun install
bun run tauri dev            # development window
```

The core must be running on `127.0.0.1:8787`: `python -m aihome_cc` in `core` (data folder — the `MOZOK_DATA`
environment variable). Tests: `python core/tests/run_all.py`; interface checks: `bun run check` and `bun run i18n`
in `app`.

A full local build — pages, the embedded Python with the core, the exe and the NSIS installer — is
`python build.py` in the repository root. Without the project's update key (it is not in the repository) the
build produces no update files of its own. It still checks for official releases and will offer them when a newer
version appears; decline, and keep automatic install off, if you want to stay on your own build.
Releases are built by GitHub Actions when a `vX.Y.Z` tag is pushed (the version lives in
`app/src-tauri/tauri.conf.json`, `app/src-tauri/Cargo.toml`, `app/package.json` and `core/aihome_cc/__init__.py`).

### Try it without Home Assistant

In the app on Windows: the first-run wizard has **Try it without Home Assistant**. It starts a made-up home next to your
Mozok and opens it in the browser; **Leave the demo** on that page ends it and removes its data.

From the source code:

`python core/tools/demo.py` starts a real core on a made-up home: a stand-in that answers like Home Assistant
(rooms, devices, updates, add-ons), separate ports (8797–8799) and a throwaway data folder. It keeps away from
the data and ports of a Mozok installed on the machine and from the Windows password store, talks to no real
Home Assistant, and never starts Claude Code: conversations and errands work with a made-up agent that has a few
prepared answers, with no model and no subscription (`--no-agent` turns it off). The first-run wizard sees a made-up
computer. It is still a real core on your computer: it checks the internet connection and disk space, and its
backups page makes real copies, but only inside the demo folder. The Data page has a model of the made-up home and nine days of its events.
Add `--lang en` for English names. With the interface built (`bun run build` in `app`) the script prints an address for the
browser; or open the development window on it with the parameters it prints (`bun run dev` in `app`, then `http://localhost:1420/?core=…&token=…`).

`python core/tools/demo_shots.py` takes the screenshots above from that demo (it needs Edge or Chrome).

## Layout

- `app/` — the window (Tauri 2, Rust) and the interface (Svelte 5, TypeScript).
- `core/` — the core (Python): watchdog, jobs, backups, agents, API.
- `integrations/home-assistant/` — the integration for Home Assistant.
- `docs/ARCHITECTURE.md` — architecture, requirements, security model (in Ukrainian).
- `docs/PLUGINS.md` — how to write a plugin. `docs/ROUTERS.md` — how to add a router (both in Ukrainian).

## Licence

© 2026 Vadym Slyva (Plum). All rights reserved. The source is published so that you can read and audit what the
program does and build it for yourself; it is not open source, and it may not be redistributed or reused in other
projects. Terms: [LICENSE](LICENSE).
