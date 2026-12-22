# Home

English · [Türkçe](tr/home.md)

> "Turn off the screen"\
> "Who is on the network?"\
> "Open Netflix on the TV"\
> "How much battery does my phone have?"

## The computer

Lock, screen off, sleep, hibernate, restart, the power plan and the brightness. Sleep, hibernate and restart ask first.

- For the brightness of an external monitor, DDC/CI must be on in the monitor's own menu.
- On Linux, ALICE uses what your desktop has, such as `brightnessctl` and `powerprofilesctl`.
- On macOS, brightness needs `brew install brightness`. There are no power plans.

### Waking it up

ALICE can't wake the computer she runs on, but a Wake-on-LAN app on your phone can. Ask her "what do I need for
Wake-on-LAN?" and she shows the address and what still has to be switched on. She can wake other computers in the house.

## Wi-Fi and the network

The connection and its strength, networks around you, connecting to one, and who is on the network.

If your modem has UPnP on, she also reads its model, its speed and your address on the internet. Some ZTE modems
(ZXHN H3600, H1600) can also list their devices and be restarted: add `MODEM_PASSWORD=...` to `~/.alice/.env`. The
password isn't sent to any model.

## Android TV and phone

ALICE uses ADB, Google's tool for this. On Windows: `winget install Google.PlatformTools`.

1. **On a TV:** Settings, Device Preferences, About, press **Build** seven times. Then switch on network debugging in the
   developer options. **On a phone** (Android 11 and later): developer options, **Wireless debugging**.
2. Say "find the TV", or "pair my phone" and tell her the code on its screen.
3. Allow the connection on the device.

Then she can switch it on and off, press keys, open apps and videos, type and take a picture of the screen. On a phone
she also reads the battery and notifications, and sends files to it.

## Samsung TV

Nothing has to be installed on the TV. With it switched on, say "find the TV" and press **Allow** on the TV. ALICE
changes volume, channel and source, and opens apps and YouTube videos.

To switch it on she needs **Power On with Mobile**, under Settings, General, Network, Expert Settings on the TV.

This needs the Phone app feature or the `home` part ([Install](install.md#with-pip)).
