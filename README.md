# Fichero network printer

Makes a Fichero A4 (model 6181) show up as a normal printer in your network, for phones and computers, without installing anything
on them. A Linux machine near the printer passes the pages on over Bluetooth.

## What you need
- A Linux machine with Docker and Bluetooth, a few metres from the printer. Docker Desktop on Windows or Mac can't use Bluetooth.
- Its Bluetooth service has to be running. This should list a controller: `bluetoothctl list`
- Its service for finding devices in the network has to be running. This should say `active`: `systemctl is-active avahi-daemon`.
  If not, install the package `avahi-daemon` (`avahi` on Fedora and Arch). It needs no settings.
- If it has a firewall: let in TCP port 8631 and UDP port 5353.

With **rootless Docker**, also put this in a file named `.env` next to `compose.yaml`:

```
FICHERO_USER=0:0
```

User 0 of a rootless container isn't root, but the user that runs Docker. Other users don't exist on the host, so its message bus
doesn't talk to them. With normal Docker leave this out, because there 0 is really root.

## Start it
```bash
docker compose up -d --build
```

"Fichero A4" should now be in the print dialog of devices in the same network. Guest Wi-Fi usually keeps devices apart, so it won't
be found from there. Where a printer has to be added by its address, this is it, with the address of the Linux machine:
`ipp://192.168.1.10:8631/ipp/print`

The printer can stay switched off until you print. A job waits up to 15 minutes for the printer, and as long for new paper. Only one
device can use the printer at a time, so close other apps for it. It doesn't need to be paired.

To see what happens:

```bash
docker compose logs -f
```

### Settings
They go into `.env`, followed by `docker compose up -d`:

| Setting | Meaning |
|---|---|
| `FICHERO_NAME` | The name in the network, `Fichero A4` unless you change it |
| `FICHERO_PAPER` | `roll` (the default), `sheet` or `tattoo` |
| `FICHERO_DARKNESS` | 0 to 4, 2 is the default |

Some print dialogs let you choose the paper for one job. There, a roll is called "continuous" and a sheet "stationery".

## Try only the Bluetooth part
```bash
docker compose run --rm bluetooth find
```

```bash
docker compose run --rm bluetooth test --paper roll
```

This prints 6 cm. To see whether the data arrives fast enough, print a whole page with `--size a4`. To see more, write `-v` before
`test`.

## Security
There are two containers, and they share only a socket:

- `network` talks to the devices in your network. It has no access to Bluetooth or to the message bus of the host.
- `bluetooth` has no network. It gets the message bus of the host (`/run/dbus`), to use the host's services for Bluetooth and for
  announcing the printer. That is the one thing it could misuse: whoever controls this container can also use other Bluetooth
  devices of this machine, and whatever else the bus offers to ordinary users.

Both run as `nobody` (or as you, with rootless Docker), without capabilities, and can't write to their file system.

Like most printers at home it has no password and no encryption: everybody in your network can print, and could read along. Don't make
port 8631 reachable from the internet.

If it says "This machine doesn't let the container use Bluetooth", see `security_opt` in `compose.yaml`.

## Development
- `network/fichero-network.c`: the printer that the network sees, with [PAPPL](https://www.msweet.org/pappl/)
- `fichero/service.py`: takes the pages from there through a socket, and prints them. Describes the protocol between the two
- `fichero/page.py`: turns gray pages into dots
- `fichero/avahi.py`: announces the printer
- `fichero/printer.py`: flow control, waiting and errors
- `fichero/protocol.py`: the commands of the printer
- `fichero/bluetooth.py`: finding the printer and connecting to it over Bluetooth Classic

```bash
pip install -r requirements.txt && python -m unittest
```

The printer commands are based on [fichero-desktop](https://github.com/Dilaaw/fichero-desktop), see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
