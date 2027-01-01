# Mozok on Linux

[Українською](LINUX.uk.md)

Mozok runs as a service. On a server you use it from a browser on another computer or a phone; on a computer with a desktop
there is also [a window](#a-computer-with-a-desktop). It needs:

- Ubuntu 22.04 or 24.04, or Debian 12 or 13, on an ordinary 64-bit processor (x86_64). There is no build for ARM yet.
- 2 GB of free space for the program, and ports 8787 and 8788 (TCP and UDP) not taken by anything else.
- Root once, for the installation. Mozok itself does not run as root.

## A computer with a desktop

For Ubuntu 22.04 or 24.04 download `mozok-desktop_amd64.deb` from the [latest release](https://github.com/V-Plum/mozok/releases/latest) and
install it:

```sh
sudo apt install ./mozok-desktop_amd64.deb
```

Open Mozok from the list of applications and choose “On this computer”. The system asks for an administrator's password, and the window
installs the service, shows the recovery key and asks you to think of a PIN. Nothing has to be typed in a terminal. Save the
recovery key outside this computer. If you missed it, `sudo cat /etc/mozok/vault.key` shows it.

- The service works on when the window is closed, and starts with the computer.
- Access from the network stays off until you switch it on in the settings; the window on this computer does not need it.
- The same window can also open Mozok on another computer in your network.
- A hotkey for the voice works in an Xorg session. In a Wayland session programs do not hear keys pressed in other windows; the wake word
  works in both.
- Without a tray, as in plain GNOME, closing the window quits it; the service works on, but there are no notifications from the window until you open it again.

## A server

Download `mozok-linux-x86_64.tar.gz` from the [latest release](https://github.com/V-Plum/mozok/releases/latest) on the server:

```sh
curl -fLO https://github.com/V-Plum/mozok/releases/latest/download/mozok-linux-x86_64.tar.gz
tar -xzf mozok-linux-x86_64.tar.gz
cd mozok-*/
sudo ./install
```

To check the file first, use [minisign](https://jedisct1.github.io/minisign/) with Mozok's key:

```sh
curl -fLO https://github.com/V-Plum/mozok/releases/latest/download/mozok-linux-x86_64.tar.gz.minisig
minisign -Vm mozok-linux-x86_64.tar.gz -P RWQrzjUyt4I8X5pnOQe1V5JGmPB04jMdnvEL121DFHKYf7Udwv+DzyRz
```

The installer shows the **recovery key** for the passwords Mozok keeps (Home Assistant's token and the like). Save it somewhere
other than this server: without it a backup of the data cannot be opened.

Then it gives a link for the browser:

1. Choose a PIN. Mozok asks for it before important changes.
2. Open the link on your computer or phone. The browser warns that it does not know the certificate. Compare the SHA-256
   fingerprint it shows with the one in the console, and go on only if they are the same.
3. Type the four digits from the page into the console.

That browser is now the owner's device, and the wizard takes it from there. For another browser, or if the link has run out:
`sudo mozok owner`. To revoke every owner's device and choose a new PIN: `sudo mozok owner --reset`.

If the installation was cut short, run `sudo ./install` again: it clears away what was left and starts over.
If it says that Mozok is installed already, but Mozok does not work, run `sudo mozok uninstall` first: the data stay.

## Agents

Claude Code and Codex work under a user of their own, `mozok-agent`, which cannot read Mozok's data, passwords or code. The
wizard installs them and opens the sign-in. Codex runs commands in a sandbox that needs `bubblewrap`; the wizard says so if it is
missing or if Ubuntu 24.04 does not let it work, and shows the commands that fix it.

## Update

```sh
sudo mozok update
```

It takes the newest release, checks its signature and puts it next to the present one. If the new version does not start, the
present one comes back by itself; the same happens if the power goes out halfway. The agents' work is interrupted.

The same command then updates the window, if it is installed here. An open window moves to its new version once you close it to the tray,
minimize it or open it again. If only the window is installed, and Mozok is on another computer, install the new `.deb` over the old one.

`apt upgrade` does not update Mozok: it comes from no repository. Nothing is updated without your command.

## Remove

```sh
sudo mozok uninstall            # the data and the key to the passwords stay
sudo mozok uninstall --purge    # everything goes, the agents' files included
sudo apt remove mozok-desktop   # the window; it does not touch the service
```

## Where things are

| | |
|---|---|
| `/opt/mozok` | the program: the version in use and the previous one |
| `/var/lib/mozok` | settings, history, encrypted passwords |
| `/var/lib/mozok-agent` | the agents' files and conversations |
| `/etc/mozok/vault.key` | the key to the passwords |
| `/usr/local/lib/systemd/system/mozok*` | the services; your own changes go into `systemctl edit`, an update does not touch them |

For a full backup keep `/var/lib/mozok`, `/var/lib/mozok-agent` and, separately from them, the recovery key. To restore on a new server,
put the folders back, run the installer in a terminal and enter the recovery key when it asks.

## If something is wrong

```sh
systemctl status mozok mozok-agent
sudo journalctl -u mozok -n 50            # the core
sudo journalctl -u mozok-update -n 50     # the last update
```

If a firewall is on, open TCP 8788 to your home network: `sudo ufw allow from 192.168.0.0/16 to any port 8788 proto tcp`. Port 8788 is for
the home network only; do not open it to the internet.
