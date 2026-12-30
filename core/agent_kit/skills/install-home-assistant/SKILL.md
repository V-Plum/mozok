---
name: install-home-assistant
description: Help a person who has no Home Assistant yet choose where to run it and install it. Use when no Home Assistant exists in the home, when the person asks how to install it, or when a new virtual machine with Home Assistant OS does not come up.
---

# Installing Home Assistant

## Choose the place first

Ask two things: is there a computer that is always on, and does the person plan Zigbee or other USB radios.

| Situation | Suggest |
|---|---|
| Wants it simple, may buy a device | Home Assistant Green or another small dedicated box |
| Has a spare mini PC | Home Assistant OS directly on it (this erases the disk) |
| This Windows computer is always on | Home Assistant OS in a virtual machine |
| Has a NAS that runs virtual machines | Home Assistant OS in a virtual machine there |

Home Assistant OS is the best default: add-ons, backups and updates all work. A container has no add-ons.
A home that depends on it should not live on a laptop or a computer that is switched off at night. Say so.

## Virtual machine in VMware Workstation

Mozok can do it: `mozok_setup_do` with `vm_create` and an empty folder on a disk with at least 40 GB free. It downloads the official image,
checks its checksum, creates the machine and starts it. Progress is in the `vm` step of `mozok_setup_status`.

If VMware is missing, the person installs it from the vendor's site. Do not download installers from other places.

## VirtualBox or Hyper-V

Mozok does not create these machines. Open https://www.home-assistant.io/installation/windows/ with the person and follow it. Most failures come from:
- the firmware is BIOS instead of UEFI, or Secure Boot is on;
- the network is NAT instead of bridged, so nobody in the home sees the machine;
- an empty disk was created instead of the downloaded image.

## First start

- The first start takes up to 20 minutes. The page is http://homeassistant.local:8123, or the machine's IP address with port 8123.
- The person creates the owner account themselves. Do not ask for the password.
- Then go back to the `home` step and connect Mozok.

## It does not come up

1. `mozok_setup_vm`: is the machine running, is the firmware `efi`, is the network `bridged`.
2. `mozok_setup_do` with `vm_console`: ask what the screen shows. The `ha >` prompt with an address means the system is fine and the network is the problem.
3. The page opens with the IP address but not by name: use the IP address.
4. A VPN on this computer often hides devices in the home network. Ask to turn it off for a test.
