---
name: updates-restarts
description: Updating or restarting Home Assistant, its add-ons and integrations through Mozok's supervised runs. Use when the person asks to update, restart or reload something, or asks what an update changes.
---

# Updates and restarts

Use Mozok's supervised runs, never a bare service call. A run takes a snapshot of the home, sets a quiet window, acts,
waits until things settle, and compares before with after.

## Before an update

1. `mozok_updates_list`: what is available, which version is installed.
2. Read the release notes between the two versions, not only the last one. Look for breaking changes that touch
   integrations this home really has: check with `mozok_ha_states` and `mozok_restart_targets`.
3. Tell the person in a few lines: what they gain, what may break here, how long the home is without control, whether a
   recent backup exists. Recommend one answer: now, later, or skip.
4. One update at a time. If two go in together and something breaks, you cannot tell which.

Good reasons to wait: the first release of a month, no recent backup, people are asleep or away and depend on the home,
a reported problem with hardware this home has.

## Running

- `mozok_update_install` for add-ons and integrations; `mozok_restart` for `core`, `addon` or `entry`. Both ask the person.
- Home Assistant Core, the operating system and Supervisor are updated by the person in the Mozok window. Prepare the
  summary and let them press the button. Device firmware is not installed from Mozok at all.
- Follow with `mozok_ops_status`. Do not start a second run while one is active.

## After

- Read the comparison: entities that became unavailable, integrations that did not load, automations that turned off.
- Zigbee devices and cameras need minutes, some Zigbee switches up to an hour. Look again before you call it a fault.
- Check that something real works: one automation ran, a camera shows a new picture, a notification can be sent.
- Report both sides: what is confirmed, and what you will know only later.

## If add-on updates are blocked

A message that Supervisor's plugins are not up to date means Supervisor itself is behind. The add-on is not the problem and
restarting Home Assistant does not help. The person needs to update Supervisor, or allow it to update itself.
