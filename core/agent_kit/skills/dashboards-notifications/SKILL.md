---
name: dashboards-notifications
description: Principles for Home Assistant dashboards and for notifications that people do not learn to ignore. Use when the person wants a dashboard, a card, an alert, or complains about too many messages.
---

# Dashboards and notifications

## Notifications

Before you add one, ask: can the home fix it by itself? A light that turns on at dusk is better than a message that it is
dark. Notify when a person must act, or when something cannot be undone.

- **Who.** Residents get only what matters to all of them, in plain words: power is out, water on the floor, the gate stays
  open. Faults of integrations, disks and cameras go to the owner alone.
- **What.** Say what happened, where, and what to do. Not `binary_sensor.example: on`.
- **How often.** On the change, not on every check. Wait a few minutes before reporting something that often recovers. One
  summary for several problems with one cause. A message when it is over, if the first one worried people.
- **When.** At night only what is worth waking up for.
- A message must not carry a button that opens or unlocks something, unless the owner asked for exactly that.
- Notification services change between Home Assistant versions. Read the current fields with `mozok_ha_services` for `notify`
  or the messenger's domain, and check the automation's trace after its next real run.

"Sent without error" is not "received". Ask the person once whether it arrived.

## Dashboards

Mozok does not edit dashboards. Prepare the card's YAML and tell the person where to paste it.

- People find things by place. Do not move or rename what they use every day. Add to it, or change the one thing asked.
- Show what is needed at a glance, dense and calm. Colour means state, not decoration.
- A card for a rare event (power cut, leak) appears by condition, below or beside, without shifting the rest.
- Check every entity id with `mozok_ha_states` before you put it in a card.
- Look at it on a phone too: `mozok_dashboard_look` with `size: phone`, after the person has pasted the change. Most people use it there.
- Temporary readings and debug values belong to a separate page.
