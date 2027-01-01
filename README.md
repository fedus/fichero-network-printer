# Fichero network printer

Will make a Fichero A4 (model 6181) show up as a normal printer in your network, for phones and computers, without installing
anything on them.

**So far this only has the Bluetooth part**: it finds the printer and prints a test page. The network part comes next.

## What you need
- A Linux machine with Docker and Bluetooth, a few metres from the printer. Docker Desktop on Windows or Mac can't use Bluetooth.
- Its Bluetooth service has to be running. This should list a controller: `bluetoothctl list`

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

## Development
- `protocol.py`: the commands of the printer
- `printer.py`: flow control, waiting and errors
- `bluetooth.py`: the connection, the only part that knows about Bluetooth

```bash
pip install -r requirements.txt && python -m unittest
```

The printer commands are based on [fichero-desktop](https://github.com/Dilaaw/fichero-desktop), see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
