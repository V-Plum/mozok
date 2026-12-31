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

It needs three things: the level Full, voice requests turned on in Mozok, and your choice in the options of this
integration of who may talk to it - only administrators, or everyone. Think before you choose everyone: the agent works
on the PC where Mozok runs, it can read what Mozok sees at home, and whatever you allowed it for good in Mozok it does without
asking. Everyone means everyone who can use the assistant of this Home Assistant: people without administrator rights, voice
devices, and those who come in from outside the home. Actions you have not allowed still wait for you in the Mozok window.

With the level Full, whoever holds the key can use the command line of that PC. Home Assistant keeps the key in its
configuration, so it is in its backups too. If you do not need the agent, choose View or Actions. You can disconnect
Home Assistant in the Mozok window at any time.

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
