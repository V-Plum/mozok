# Mozok for Home Assistant

Connects [Mozok](https://github.com/V-Plum/mozok), the program on a Windows PC that watches over your home, to
Home Assistant. Nothing goes through the internet: Home Assistant talks to that PC directly, encrypted.

## What you get

- **State**: running, restarting, switched off, network access turned off, or not answering. If Mozok falls silent for
  five minutes without saying goodbye, Home Assistant shows a repair issue. If you switched Mozok off yourself, it does
  not. Shutting down Windows itself counts as silence: Mozok has no time to say goodbye then.
- **Problems** Mozok sees at home, with their names, and **requests waiting** for you.
- **Quiet mode**: no notifications from Mozok until you turn it off. Needs the level Actions or Full.
- **Conversation agent**: pick Mozok in a voice assistant, and the agent on that PC answers. Off until you turn it on.

When Mozok already reports its state over MQTT or with its heartbeat, State is not created a second time.

## The conversation agent

It needs three things: the level Questions, voice requests turned on in Mozok, and your choice in the options of this
integration of who may talk to it - only administrators, or everyone. Everyone means everyone who can use the assistant of
this Home Assistant: people without administrator rights, voice devices, and those who come in from outside the home.

With the level Questions the agent answers in a conversation of its own. It can read what Mozok sees at home, but has no
commands and no files on that PC, and every action it wants waits for you in the Mozok window: what you allowed for good in
other conversations does not count here. It can still tell what it knows about your home, so choose everyone only if that is fine.

Home Assistant keeps the key of this connection in its configuration, so it is in its backups too. With the level Questions
the key opens only the state for the sensors and the questions. With the level Full whoever holds it can use the command line
of that PC. Connections made with Full keep working as they are; the integration offers to change the level, and that takes one
click in the Mozok window. If you do not need the agent, choose View or Actions. You can disconnect Home Assistant in the Mozok
window at any time.

## Connect

1. In the Mozok window: Settings → Network access, turn it on. The connection has to be encrypted.
2. There is no HACS package yet. Copy `custom_components/mozok` into the `custom_components` folder of Home Assistant and restart it.
3. Home Assistant finds Mozok itself. If it does not (another network segment), add the integration by hand and
   enter the address of the PC.
4. Compare the key on the screen with the one in the Mozok window, then enter the one-time code from Mozok.

Requires Home Assistant 2026.10 or newer. Everything about Mozok opens on its own page, from the device page in Home
Assistant; there is no side panel, because the page of Mozok does not let itself be embedded in others.

## Tests

`pip install -r tests/requirements.txt`, then `pytest` in this folder (Python 3.14, Linux or macOS). They run a real
Home Assistant against a stand-in Mozok.
