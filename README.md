# Fichero network printer

Will make a Fichero A4 (model 6181) show up as a normal printer in your network, for phones and computers, without installing
anything on them.

**So far this only has the Bluetooth part**: it finds the printer and prints a test page. The network part comes next.

## What you need
- A Linux machine with Docker and Bluetooth, a few metres from the printer. Docker Desktop on Windows or Mac can't use Bluetooth.
- Its Bluetooth service has to be running. This should list a controller: `bluetoothctl list`

## Once on the host
The printer speaks both Bluetooth Classic and Low Energy. We need Low Energy, but Linux chooses Classic, and only lets us change
that for the printer when the experimental features of its Bluetooth service are on (BlueZ 5.80 or newer, see
`bluetoothctl --version`):

```bash
sudo sed -i 's/^#\?[[:space:]]*Experimental[[:space:]]*=.*/Experimental = true/' /etc/bluetooth/main.conf
```

```bash
sudo systemctl restart bluetooth
```

With an older version, set `ControllerMode = le` in the same file instead. Then this machine can't use Bluetooth Classic at all
anymore, which many speakers, headsets and keyboards need.

## Try it
Switch the printer on, and close the apps that use it: it takes one connection at a time. It doesn't need to be paired.

```bash
docker compose build
```

```bash
docker compose run --rm fichero find
```

```bash
docker compose run --rm fichero test --paper roll
```

`--paper` is `sheet`, `roll` or `tattoo`, and `--darkness` goes from 0 to 4. To see more, write `-v` before `test`.

## White lines
White lines across dark areas mean that the data arrives too slowly. The printer takes a few packets, and then the next ones have to
wait until it accepts more. Linux talks to it only every 30 to 50 ms, while phones do so every 11 to 15 ms when they're in a hurry.
To get the same on Linux, set these in the `[LE]` section of `/etc/bluetooth/main.conf`, and restart Bluetooth. The unit is 1.25 ms.
It counts for all Low Energy devices that this machine connects to:

```
MinConnectionInterval=9
MaxConnectionInterval=12
```

A Bluetooth adapter that other programs use a lot also slows it down. Then a USB stick just for the printer helps.

## Security
The container runs as `nobody`, without capabilities, without a network, and it can't write to its file system. It only gets the
message bus of the host (`/run/dbus`), to use the host's Bluetooth service. That is the one thing it could misuse: whoever controls
the container can also use other Bluetooth devices of this machine, and whatever else the bus offers to ordinary users.

**Rootless Docker** works too. Put this in a file named `.env` next to `compose.yaml`:

```
FICHERO_USER=0:0
```

User 0 of a rootless container isn't root, but the user that runs Docker. Other users don't exist on the host, so its message bus
doesn't talk to them. With normal Docker leave this out, because there 0 is really root.

If it says "This machine doesn't let the container use Bluetooth", see `security_opt` in `compose.yaml`.

## Development
- `protocol.py`: the commands of the printer
- `printer.py`: flow control, waiting and errors
- `bluetooth.py`: the connection, the only part that knows about Bluetooth

```bash
pip install -r requirements.txt && python -m unittest
```

The printer commands are based on [fichero-desktop](https://github.com/Dilaaw/fichero-desktop), see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
