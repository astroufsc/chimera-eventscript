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
      camera: /Camera/0
      camera_readoutcomplete_script: /path/to/on_readout.sh
      script_timeout: 600  # seconds; a script still running then is killed
```

The configured script runs as `script <image_basename> <IMAGETYP>` after each
camera readout completes. IMAGETYP is read from the local file; when the frame
was saved on another machine, the script gets `UNKNOWN`. A non-zero exit
status is logged as a warning.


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
