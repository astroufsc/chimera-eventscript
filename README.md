# Eventscript

Chimera controller that runs scripts on instrument events

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera).

## Installation

```bash
pip install -U chimera_eventscript
```

Or install from source:

```bash
pip install -U git+https://github.com/astroufsc/chimera-eventscript.git
```

## Configuration Example

Add the following to your `chimera.config` file:




```yaml
controllers:
    - name: eventscript
      type: EventScript
      camera: /Camera/0                 # or <host>:<port>/<Class>/<name> on another machine
      camera_readoutcomplete_script: /path/to/on_readout.sh
      camera_readoutcomplete_args: "{name} {imagetyp}"   # the default
      script_timeout: 600  # seconds; a script still running then is killed
      images_dir: null     # or where this host sees the camera's frames, e.g. /data/images
      image_wait: 60       # seconds to wait for a frame to appear
      heartbeat: 10        # seconds between checks that the camera is up
```

After each camera readout, the script runs as `script <name> <IMAGETYP>`:

- `<name>` is the frame's file name from the event, without a final `.fz`.
- `<IMAGETYP>` is read from the frame's headers: the primary header, or
  extension 1 of a tile-compressed `.fz`, whose primary header is empty. Only
  the headers are read, and only from a local file: the frame is never
  downloaded from the camera's image server. A camera may instead send
  `IMAGETYP` with the event, as a keyword argument of `readout_complete`; it is
  then used as sent.

With `images_dir` unset, the frame is read at the path in the event. With it
set, the frame is looked for at `<images_dir>/<night>/<file name>`, where
`<night>` is the date of the last local noon (`YYYYMMDD`, as the image
server's `$LAST_NOON_DATE`); a published `name.fits` is also looked for as
`name.fits.fz`. If no `IMAGETYP` is found within `image_wait` seconds, the
script runs with `UNKNOWN`.

`camera_readoutcomplete_args` is split as a shell would split it, and each
word is formatted with `{name}`, `{filename}` (the name as published),
`{imagetyp}` and `{path}` (the frame's file on this host). A non-zero exit
status is logged as a warning.

The subscription lives in the camera's chimera, so it is lost when that
restarts. Every `heartbeat` seconds the controller pings the camera, and
subscribes again when the camera answers after not answering, or when its
bus has dropped the connection to the camera's bus. A camera that is not up
when the controller starts is subscribed to when it comes up. For events to
arrive, the camera's machine must reach this chimera's `host` and `port`, so
`host` must be an address the camera can connect to, not `127.0.0.1`.


## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-eventscript.git
cd chimera-eventscript

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-eventscript
