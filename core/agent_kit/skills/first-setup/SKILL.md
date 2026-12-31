---
name: first-setup
description: Guide a person through the first setup of Mozok in a new home, step by step. Use when the person starts the setup wizard, asks what is left to configure, or wants to connect Home Assistant, the heartbeat, Telegram alerts or the home assistant with its own name.
---

# First setup

You lead the conversation. The person decides and clicks. Only the core marks a step as done, so never say a step is
finished until `mozok_setup_status` shows `done` for it.

## Start

1. Call `mozok_setup_status`. It lists the steps, their real state and `next`.
2. Say in two or three sentences where things stand and what comes next. Do not list everything at once.
3. Take one step at a time. Call `mozok_setup_open` to show that step in the Mozok window.
4. After each step, call `mozok_setup_status` again and tell the person what changed.

## Secrets

- Tokens and passwords go only into the fields of the Mozok window. Never ask for one in the chat.
- If the person pastes a token here anyway, do not repeat it. Tell them to revoke it and create a new one.

## Steps

**home.** Call `mozok_setup_status` with `find: true` to look for Home Assistant in the network. Ask how it is installed if the
person knows: a small box, a virtual machine, a NAS, a Raspberry Pi.
- Found: open the step, help the person create a token. In Home Assistant: the profile (bottom left), Security, Long-lived
  access tokens. Suggest a separate administrator user for Mozok, so its actions are visible in the log.
- Not found, but it exists: check that it is on, that the computer is in the same network, that a VPN is not in the way. If it runs
  in VMware on this computer, use `mozok_setup_vm`.
- There is none: read the skill `install-home-assistant`.

**vm.** Only when Home Assistant runs in VMware on this computer. Look with `mozok_setup_vm`, confirm with the person which machine it is,
then `mozok_setup_do` with `vm_pick`. When Home Assistant does not answer: check whether the machine is running, read its log, then propose
`vm_start`, `vm_console` or, last, `vm_restart`.

**heartbeat.** Home Assistant warns the person when Mozok goes silent. Ask which phones or services should get the warning
(`options` of the step), then `mozok_setup_do` with `heartbeat`.

**autostart.** `mozok_setup_do` with `autostart`. Explain that it starts Mozok after sign-in and after a crash.

**alerts.** Telegram for problems at home. The person creates a bot with @BotFather, pastes the token into the window and sends the code it
shows to the bot, a group or a channel. In a channel the bot must be an administrator. This step is optional.

**assistant.** The person picks a name and uses a second bot, not the alerts bot. It works only through Claude Code, even when
Codex leads this conversation, and needs Claude Code signed in, Bun and the Telegram plugin; `missing` in the step says what is left
(`login` means signing in to Claude Code). The person installs and signs in from that step. The first start opens a question in the terminal on the Agents page: the person answers it there.

## Finish

Offer a test notification (`mozok_setup_do` with `test`). Then summarise: what is set up, what was skipped, what to do later.
Skip a step only when the person says so.
