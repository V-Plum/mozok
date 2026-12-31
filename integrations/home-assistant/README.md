# Mozok for Home Assistant

Connects [Mozok](https://github.com/V-Plum/mozok), the program on a Windows PC that watches over your home, to
Home Assistant. Nothing goes through the internet: Home Assistant talks to that PC directly, encrypted.

## What you get

- **State**: running, restarting, switched off, or not answering. If Mozok falls silent for five minutes without
  saying goodbye, Home Assistant shows a repair issue. If you switched Mozok off yourself, it does not.
- **Problems** Mozok sees at home, with their names, and **requests waiting** for you. When Mozok already publishes its
  state over MQTT, State and Problems are not created a second time; the repair issue works either way.
- **Notifications**: a switch that silences and restores them. Needs the level Actions or Full.
- **Conversation agent**: pick Mozok in a voice assistant, and the agent on that PC answers. Needs the level
  Full.

## Before you choose the level Full

With the level Full, whoever holds the key can do in Mozok almost everything you can, including the command line of
that PC. Home Assistant keeps the key in its configuration, so the key is in its backups too. If you do not need the
conversation agent, choose View or Actions. You can disconnect Home Assistant in the Mozok window at any time.

## Connect

1. In the Mozok window: Settings → Network access, turn it on. The connection has to be encrypted.
2. Copy `custom_components/mozok` into the `custom_components` folder of Home Assistant and restart it.
3. Home Assistant finds Mozok itself. If it does not (another network segment), add the integration by hand and
   enter the address of the PC.
4. Compare the key on the screen with the one in the Mozok window, then enter the one-time code from Mozok.

Requires Home Assistant 2026.10 or newer. Everything about Mozok opens on its own page, from the device page in Home
Assistant; there is no side panel, because the page of Mozok does not let itself be embedded in others.

## Tests

`pip install -r tests/requirements.txt`, then `pytest` in this folder (Python 3.14, Linux or macOS). They run a real
Home Assistant against a stand-in Mozok.
