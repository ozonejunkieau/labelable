# Labelable - Developer Guide

## Project Overview

Labelable is a label printing API and web UI designed for home use, primarily as a Home Assistant add-on. It supports Zebra ZPL and EPL2 thermal printers via TCP or serial connections, and Brother P-Touch label printers via USB, remotely via the bridge daemon, or over the network via an ESP32-P4 labelable-usb board. That one board also reaches Zebra ZPL and EPL2 USB printers (several printers through a hub).

## Development Setup

This project uses [UV](https://github.com/astral-sh/uv) for dependency management and [just](https://github.com/casey/just) as a command runner.

```bash
# Install dependencies
just install     # or: uv sync --all-extras

# Run development server
just run         # starts on http://localhost:7979

# Run tests
just test        # or: uv run pytest

# Format and lint
just fmt
just lint

# Install pre-commit hook (runs lint + tests before each commit)
ln -sf ../../scripts/pre-commit .git/hooks/pre-commit
```

### Packaging: core and extras

The base `labelable` install is the template engine only (pydantic, jinja2,
pyyaml, pillow, barcode libraries, fonttools, httpx). The `bridge` extra adds
aiohttp, pyserial and pyusb for `labelable-bridge` / `labelable-ptouch`;
`server` adds that plus fastapi, fastui, uvicorn, pydantic-settings and
python-multipart. The dev group depends on `labelable[server]`, so `uv sync`
is enough for the tests. Both Dockerfiles sync `--extra server` and start with
`uv run --no-sync` - a bare `uv run` re-syncs the default dev group at
container start, which downloads basedpyright (and fails offline).

Rules that keep the core importable without the extras:

- Nothing reachable from `labelable.templates`, `labelable.models` or
  `labelable.cli.render` may import a server/bridge module at module level.
- `printers/__init__.py` loads transport classes lazily (PEP 562). Importing
  any `labelable.printers.*` submodule runs it, and the image engine imports
  the dependency-free `ptouch_protocol` from there.
- Entry points that need an extra import it via `_extras.missing_extra`,
  which exits with an install hint. Keep `_EXTRA_MODULES` in step with
  pyproject (`tests/test_packaging.py` checks both, and renders every format
  with the extras' modules blocked).

## Architecture

```
src/labelable/
├── app.py              # FastAPI application factory
├── config.py           # Pydantic settings, loads config.yaml, HA auto-discovery
├── queue.py            # In-memory print queue with expiry
├── printing.py         # Shared print path: printer selection, rendering, job submit
├── __main__.py         # Entry point (uv run labelable)
├── _extras.py          # Install hint when an optional extra is missing
├── models/             # Pydantic data models
│   ├── printer.py      # Printer configuration (TCP, serial, HA, bridge connections)
│   ├── template.py     # Label template definitions
│   └── job.py          # Print job representation
├── printers/           # Printer implementations
│   ├── base.py         # Abstract Printer interface with cached status
│   ├── zpl.py          # Zebra ZPL (TCP/serial/HA)
│   ├── epl2.py         # Zebra EPL2 (TCP/serial/HA)
│   ├── epl2_net.py     # Networked Zebra EPL2 (ESP32-P4 labelable-usb, HTTP)
│   ├── ptouch.py       # Brother P-Touch (USB via PyUSB)
│   ├── bridge.py       # Bridge P-Touch (long-polling job relay)
│   ├── http_bridge.py  # Shared HTTP plumbing for the ESP32-P4 labelable-usb bridge
│   ├── ptouch_net.py   # Networked P-Touch (ESP32-P4 labelable-usb, HTTP)
│   ├── zebra_net.py    # Networked Zebra ZPL (ESP32-P4 labelable-usb, HTTP)
│   └── ptouch_protocol.py # P-Touch PTCBP raster protocol
├── templates/          # Template engines
│   ├── engine.py       # Abstract TemplateEngine
│   ├── jinja_engine.py # Jinja2 implementation (raw ZPL/EPL2)
│   ├── image_engine.py # PIL-based image rendering
│   ├── elements/       # Element renderers for image engine
│   │   ├── base.py     # BaseElementRenderer ABC
│   │   ├── text.py     # Text with wrap/scale/circle-aware
│   │   ├── qrcode.py   # QR code via qrcode library
│   │   ├── datamatrix.py # DataMatrix via pylibdmtx
│   │   ├── code128.py  # Code 128 barcode via python-barcode
│   │   ├── image.py    # Raster images, dithered to the template palette
│   │   └── rect.py     # Filled / outlined rectangles
│   ├── converters/     # Bitmap format converters
│   │   ├── zpl.py      # Image → ZPL ^GFA command
│   │   ├── epl2.py     # Image → EPL2 GW command
│   │   ├── ptouch.py   # Image → P-Touch raster (PackBits)
│   │   └── palette.py  # RGB → indexed palette image (e-paper), dithering
│   ├── fonts/          # Font management
│   │   └── __init__.py # FontManager class
│   ├── font_manifest.py # Font metadata extraction
│   └── google_fonts.py # Google Fonts downloader
├── cli/                # CLI tools
│   ├── render.py       # labelable-render preview tool
│   ├── ptouch.py       # labelable-ptouch USB printer tool
│   └── bridge.py       # labelable-bridge USB relay daemon
└── api/
    ├── auth.py         # API key check, HA ingress trust, MCP auth wrapper
    ├── routes.py       # REST API endpoints
    ├── template_crud.py # Shared template CRUD logic (validation, disk I/O)
    ├── mcp_server.py   # MCP server tools (opt-in via mcp_enabled config)
    └── ui.py           # FastUI web interface

custom_components/zebra_printer/   # HA Custom Integration
├── __init__.py         # Integration setup, platform loading
├── manifest.json       # HACS metadata, DHCP discovery config
├── config_flow.py      # Manual IP + DHCP discovery flows
├── const.py            # Constants (OUI prefixes, commands)
├── coordinator.py      # DataUpdateCoordinator for polling
├── entity.py           # Base entity with device info
├── binary_sensor.py    # Online, head_open, paper_out, etc.
├── sensor.py           # Model, firmware, labels_printed, etc.
├── services.py         # print_raw, calibrate, feed handlers
├── services.yaml       # Service definitions for UI
├── button.py           # Calibrate, feed button entities
├── select.py           # Print density, media type selects
├── strings.json        # Config flow UI strings
├── hacs.json           # HACS repository metadata
├── translations/       # Localization
└── protocol/           # Printer protocol implementations
    ├── base.py         # Abstract protocol + PrinterStatus dataclass
    ├── zpl.py          # ZPL parsing (~HS, ~HI, ~HQOD)
    └── epl2.py         # EPL2 parsing (UQ)
```

## Configuration

### Main config (config.yaml)

```yaml
queue_timeout_seconds: 300
default_user: ""
user_mapping:
  "ha-user-uuid-here": "Display Name"

printers:
  - name: zpl-printer
    type: zpl
    connection:
      type: tcp
      host: 192.168.1.100
      port: 9100
    healthcheck:
      interval: 60
      command: "~HS"

  - name: epl2-printer
    type: epl2
    connection:
      type: tcp
      host: 192.168.1.101
      port: 1883
    healthcheck:
      interval: 60
      command: "UQ"

  - name: ptouch
    type: ptouch
    connection:
      type: usb
      # vendor_id: 0x04F9   # Brother vendor ID (default)
      # product_id: 0x20AF  # P710BT product ID (default)

  # HA Integration connection (uses zebra_printer integration as transport)
  - name: ha-printer
    type: zpl
    connection:
      type: ha
      device_id: warehouse_zebra  # Device ID from HA integration
      # ha_url: http://supervisor/core  # Default, override if needed
      # ha_token: null  # Uses SUPERVISOR_TOKEN when running as add-on

  # Bridge connection (remote P-Touch via bridge daemon)
  # Created automatically when a bridge daemon registers.
  # The daemon polls the server for jobs - no inbound ports needed.
  - name: remote-ptouch
    type: ptouch
    connection:
      type: bridge
      serial_number: "ABC123"           # USB serial for identity
      # tape_width_mm: 9               # Optional, reported by daemon

  # ESP32-P4 labelable-usb bridge: one board, several USB printers behind a
  # hub (1 P-Touch, up to 3 ZPL, up to 3 EPL2). The printer `type` picks the
  # payload; `printer` picks which device on the board (ids are listed by
  # GET /status, e.g. "zpl-46J152601234"). The older single-printer
  # connection types `ptouch_bridge` and `zebra_bridge` are deprecated
  # aliases for `usb_bridge`.
  - name: net-ptouch
    type: ptouch
    connection:
      type: usb_bridge
      host: labelable-usb-a1b2c3  # hostname or IP (DHCP - prefer the hostname)
      # port: 80
      token: "changeme"           # or LABELABLE_USB_BRIDGE_TOKEN env var
      # printer: ptouch-000F1Z123456  # optional while the board has one printer of this kind
      # media_type: 3             # ptouch: fallback only; live status wins
      # force: false              # ptouch: skip tape width validation (unsafe)

  - name: net-zebra
    type: zpl                     # or epl2
    connection:
      type: usb_bridge
      host: labelable-usb-a1b2c3
      printer: zpl-46J152601234
      # completion_timeout_s: 330 # Default 330 (zpl) / 150 (epl2); keep above the firmware's job timeout

templates_dir: ./templates
```

### Access control

Shared code is `api/auth.py`; do not duplicate key checks.

- `api_key` (when set) is required on the REST API (`verify_api_key` in
  `api/routes.py`), on `/mcp` (`auth.McpAuthMiddleware`, no query-param key) and
  on the UI action routes (`auth.require_api_key` on `submit`, `preview` and
  `reload-templates` in `api/ui.py`).
- `X-Ingress-Path` is honoured (auth bypass and `root_path` in
  `IngressPathMiddleware`) only via `auth.ingress_path(scope)`: the TCP peer
  must be in `ingress_trusted_proxies` (default `172.30.32.2`) and the request
  must arrive on `settings.port` (the ingress HTTP port). Spoofed headers are
  ignored with a warning. Tests build a genuine request with
  `TestClient(app, base_url="http://testserver:7979", client=("172.30.32.2", 1))`.
- Still uncovered: the UI's read-only pages, and REST/UI when `api_key` is unset.
- `tests/conftest.py` resets `auth` state around every test.

If you change any of this, update README "Security" in the same change.

### HA Connection Auto-Discovery

When running as a Home Assistant add-on with no printers configured (or missing
printers section), Labelable automatically discovers printers from the `zebra_printer`
HA custom integration.

```yaml
# Empty or missing printers list triggers auto-discovery
printers: []
```

**How it works:**
1. Queries the HA REST API (`/api/states`) for all entity states
2. Finds `sensor.*_language` entities (unique to zebra_printer integration)
3. Extracts device name from entity ID (e.g., `sensor.warehouse_printer_language` → `warehouse_printer`)
4. Determines printer type from the language sensor value (ZPL, EPL2, or defaults to ZPL with warning)
5. Creates `HAConnection` configurations using the device name as `device_id`

**Requirements:**
- The `zebra_printer` custom integration must be installed and configured in HA
- The Labelable add-on must have `homeassistant_api: true` permission (already set in config.yaml)
- The `SUPERVISOR_TOKEN` environment variable is automatically provided when running as an add-on

**Assumptions:**
- Device names are derived from entity IDs, not the friendly name
- Service calls use name-based lookup (supports both device UUID and entity name patterns)
- Printers are discovered regardless of online/offline status
- Unknown language values default to ZPL with a warning logged

**Discovered printer naming:**
- Printers are named with `ha-` prefix: `ha-{device_name}` (e.g., `ha-warehouse_printer`)

### MCP Server (optional)

Enable the built-in MCP server to allow AI assistants to interact with printers and templates:

```yaml
api_key: your-secret-key   # required
mcp_enabled: true
mcp_allow_template_writes: false   # default; true registers create_template/update_template
```

Install the MCP dependency: `uv sync --group mcp`

When enabled, the MCP server is mounted at `/mcp` (Streamable HTTP transport, stateless mode) behind the same
`api_key` as REST (`Authorization: Bearer` or `X-API-Key`; 401 JSON otherwise). Tools: `list_printers`,
`list_templates`, `get_template`, `preview_label` (PNG for image templates, text for Jinja), `print_label`
(reports `queued`/`printer_online` when the printer is offline), `get_job_status`, and, only when
`mcp_allow_template_writes` is true, `create_template` and `update_template`. Failures raise `ToolError`
(`isError: true`).

If `mcp_enabled` is true but `api_key` is empty, MCP is not mounted and an error is logged. If the `mcp`
package is not installed, a warning is logged and the server starts without MCP.

`labelable/printing.py` is the one print path (printer selection, `render_label`, `submit_print`,
`render_preview`) used by REST, MCP, the UI submit route and the Cloudflare consumer. Add behaviour there,
not in an entry point. `tests/test_mcp_http.py` drives the real `/mcp` route through the app lifespan.

### TLS / HTTPS

Enable HTTPS for the API and web UI using TLS certificates (e.g., from the Let's Encrypt add-on).

**Home Assistant add-on:**
1. Install and configure the Let's Encrypt add-on (writes certs to `/ssl/`)
2. Set `ssl: true` in the Labelable add-on configuration
3. The add-on runs dual mode:
   - **HTTP on port 7979** — for HA Ingress (sidebar access, internal)
   - **HTTPS on port 7980** — for external clients (enable port in add-on config)

**Certificate renewal:**
When cert files change on disk (e.g., after Let's Encrypt renewal), the add-on automatically restarts within 60 seconds to pick up the new certificates. The HA supervisor handles the restart.

**Non-HA usage:**
Set environment variables directly:
```bash
# HTTPS only (single port)
export LABELABLE_SSL_CERTFILE=/path/to/fullchain.pem
export LABELABLE_SSL_KEYFILE=/path/to/privkey.pem
uv run labelable

# Dual mode: HTTP + HTTPS on separate ports
export LABELABLE_SSL_CERTFILE=/path/to/fullchain.pem
export LABELABLE_SSL_KEYFILE=/path/to/privkey.pem
export LABELABLE_DUAL_HTTP=1
export LABELABLE_SSL_PORT=7980
uv run labelable
```

### Template Files (templates/*.yaml)

Templates are YAML files supporting two engines:
- `jinja` (default): Raw ZPL/EPL2 commands with Jinja2 templating
- `image`: Visual element-based rendering with PIL (supports QR codes, DataMatrix, text wrapping)

**Supported field types:**
- `string` - Text input
- `integer` - Numeric input (integers only)
- `float` - Numeric input (decimals allowed)
- `boolean` - Checkbox (true/false)
- `select` - Radio buttons (predefined options list)
- `datetime` - Auto-populated with current timestamp (uses `format` for strftime)
- `user` - Auto-populated from Home Assistant user (via `X-Remote-User-Display-Name` header)
- `list` - Newline-separated list of values (textarea in UI, used with batch config)
- `image` - Passed through unchanged for an `image` element: a PIL Image,
  encoded image bytes, or a base64 / data URI string (never a file path)

**Jinja Engine Example:**
```yaml
name: leftovers
description: Food container label
engine: jinja  # Optional, this is the default
dimensions:
  width_mm: 40
  height_mm: 28
supported_printers:
  - zpl
fields:
  - name: name
    type: string
    required: true
  - name: gluten_free
    type: boolean
    default: false
template: |
  ^XA
  ^FO50,50^FD{{ name }}^FS
  {% if gluten_free %}^FD!!! GF !!!^FS{% endif %}
  ^XZ
```

**Image Engine Example:**
```yaml
name: jar-label
description: Circular label for mason jars
engine: image
shape: circle  # or rectangle (default)
dimensions:
  diameter_mm: 50  # For circles; use width_mm/height_mm for rectangles
dpi: 203  # Printer DPI (default 203)
label_offset_x_mm: 2.3  # Horizontal offset for label alignment
label_offset_y_mm: 0.0  # Vertical offset
darkness: 15  # Print darkness 0-30 (ZPL ~SD command)
print_width_mm: 104  # Optional ZPL ^PW; unset keeps the printer's stored width
supported_printers:
  - zpl
fields:
  - name: title
    type: string
    required: true
  - name: code
    type: string
    required: true
elements:
  - type: text
    field: title
    bounds:
      x_mm: 5
      y_mm: 5
      width_mm: 40
      height_mm: 12
    font: DejaVuSans-Bold
    font_size: 24
    alignment: center
    vertical_align: middle
    auto_scale: true
    circle_aware: true  # Adjusts wrapping for circular labels
    wrap: true
    line_spacing: 1.3  # Multiplier for line height (1.0 = normal, 1.5 = 150%)
    vertical_align_to_ink: true  # Place by the glyphs; default false = legacy (sits low)

  - type: qrcode
    field: code
    x_mm: 25  # Center position
    y_mm: 35
    size_mm: 16
    error_correction: M  # L, M, Q, or H

  - type: datamatrix
    field: code
    x_mm: 25
    y_mm: 35
    size_mm: 12
```

**P-Touch Image Engine Example (continuous tape):**
```yaml
name: ptouch-label
description: Label for P-Touch continuous tape
engine: image
dimensions:
  width_mm: 9       # Tape width (print head direction)
  height_mm: 50     # Max label length (cropped to content)
dpi: 180            # P-Touch uses 180 DPI
supported_printers:
  - ptouch
ptouch_tape_width_mm: 9    # 6, 9, 12, 18, or 24
ptouch_auto_cut: true       # Auto-cut after printing
ptouch_chain_print: false   # Hold label in printer (no feed)
ptouch_margin_mm: 3.0       # Padding around content
fields:
  - name: title
    type: string
    required: true
elements:
  - type: text
    field: title
    bounds:
      x_mm: 0
      y_mm: 2
      width_mm: 9
      height_mm: 7
    font_size: 72
    alignment: center
    vertical_align: middle
    auto_scale: true
```

**Batch Label Example (multiple labels from a list):**
```yaml
name: heatshrink-signals
description: Heatshrink labels for signal wires
engine: image
dimensions:
  width_mm: 9
  height_mm: 50
dpi: 180
supported_printers:
  - ptouch
ptouch_tape_width_mm: 9
ptouch_auto_cut: true
ptouch_margin_mm: 1.0
batch:
  alignment: center   # left, center, or right along label length
  cut_lines: true      # 1px black lines between labels
  padding_mm: 1.5      # Padding around each label in the strip
  min_label_length_mm: 0  # Minimum label length (0 = auto)
fields:
  - name: signals
    type: list         # Renders as textarea in UI, splits on newlines
    required: true
    description: "One signal name per line"
elements:
  - type: text
    field: signals
    bounds:
      x_mm: 0
      y_mm: 0
      width_mm: 9
      height_mm: 50
    font: MartianMono-Medium
    font_size: 72
    alignment: center
    auto_scale: true
```

Batch mode is auto-detected when a template has `batch` config and a `list` field. All labels are rendered as one image strip with uniform-width labels. The UI shows a textarea for the list field; the CLI accepts `-d signals="GND\nVCC\nSDA"` or `--list-file signals=file.txt`.

### Colour displays (e-paper) and library use

An image template with a `palette` targets a colour display instead of a
thermal printer. It renders only to `png` (`render(..., output_format="png")`)
or, as a library, `ImageTemplateEngine.render_image()`, which returns a mode
`"P"` PIL image whose **palette indices follow the palette list order** - the
contract with whatever writes the panel. Without a palette, `render_image()`
returns the 1-bit image the thermal converters use.

```yaml
palette: bwry          # preset: bw, bwr, bwy, bwry, spectra6 - or a list:
# palette:
#   - black            # a named colour, or {name, rgb, measured_rgb}
#   - {name: red, rgb: "#ff0000", measured_rgb: "#9c2b25"}
background: white      # palette colour name
elements:
  - {type: rect, bounds: {...}, fill: red, outline: null, radius_mm: 1}  # before text on it
  - {type: text, field: title, color: red, ...}   # also qrcode/datamatrix/code128
  - type: image
    field: photo       # or source: logo.png (inside the engine's image_paths)
    bounds: {x_mm: 1, y_mm: 9, width_mm: 25, height_mm: 20}
    fit: cover         # contain (default), cover, stretch
    dither: floyd_steinberg   # or none
```

- Label art (text, codes, background) is drawn in exact nominal palette RGB
  with antialiasing off (`draw.fontmode = "1"`) and quantised without
  dithering, so it stays crisp. Only `image` elements are dithered.
- `measured_rgb` is the dithering LUT: what each ink really looks like on the
  panel. Dithering matches and diffuses error against measured colours; the
  output still carries the nominal `rgb`.
- Codes paste opaquely: dark modules in the element `color`, light modules in
  the template `background`. On black/white templates that is identical to the
  old 1-bit paste, so thermal output is unchanged.
- Templates without a palette may only use `black` and `white`.
- Text has a legacy vertical offset: it is drawn at the font origin, so it
  sits low by the gap above the glyphs (Pillow's `textbbox` top), and
  middle/bottom aligned text can spill out of its bounds - very visible as
  white text on a `rect` bar. `vertical_align_to_ink: true` fixes it per
  element. It is opt-in so existing labels keep their layout; turn it on for
  new templates. Horizontally `textbbox` starts at the pen origin, so there
  is no matching horizontal correction.
- `image` `source` paths resolve inside `image_paths` only (the server uses
  `templates_dir`); field values are never read as paths.
- Pixel units: `dpi` is an int, so use `dpi: 254` (1 px = 0.1 mm, exact).
  `dpi: 25.4` is rejected, and as a float it would truncate pixels.

Worked example with committed output: `examples/epaper/` (`uv run
examples/epaper/render.py`; it installs the checkout with no extras).
Re-run it and commit the PNGs when rendering changes.

Library use:

```python
engine = ImageTemplateEngine(custom_font_paths=["./fonts"], image_paths=["./images"])
template = TemplateConfig.model_validate(yaml.safe_load(path.read_text()))
image = engine.render_image(template, {"title": "A-001", "photo": pil_image})
```

## Key Design Patterns

### Async Architecture
- All printer operations are async using `asyncio`
- Each printer runs its own background task for queue processing
- TCP connections use `asyncio.open_connection`
- Serial connections use `pyserial` with executor

### Cached Printer Status
- Printers cache their online status (30s TTL)
- Background worker refreshes status every `healthcheck.interval` seconds
- Model info is parsed from healthcheck responses (~HI for ZPL, UQ for EPL2)
- Avoids blocking page renders while checking printer status

### Print Queue
- In-memory `asyncio.Queue` per printer
- Jobs expire after configurable timeout (default 5 min)
- Queue is lost on restart (intentional - no persistence)

### Home Assistant Integration
- HA Ingress provides user headers:
  - `X-Remote-User-Id` - User's UUID
  - `X-Remote-User-Name` - Username
  - `X-Remote-User-Display-Name` - Display name
- User ID can be mapped via `user_mapping` in config
- Falls back to display name, then username, then `default_user`

### HA Printer Status Sensors
To monitor printer status in Home Assistant dashboards or automations, use REST sensors.
Add to your HA `configuration.yaml`:

```yaml
rest:
  - resource: http://localhost:7979/api/v1/printers
    scan_interval: 60
    sensor:
      - name: "Label Printer Status"
        value_template: "{{ value_json[0].online }}"
        json_attributes_path: "$[0]"
        json_attributes:
          - name
          - type
          - queue_size
          - last_checked

# Or for a specific printer:
sensor:
  - platform: rest
    name: "Warehouse Printer"
    resource: http://localhost:7979/api/v1/printers/warehouse-zpl
    value_template: "{{ 'Online' if value_json.online else 'Offline' }}"
    json_attributes:
      - queue_size
      - last_checked
    scan_interval: 60
```

Note: Replace `localhost:7979` with the add-on's internal hostname if accessing from HA Core.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/printers` | List printers with status |
| GET | `/api/v1/printers/{name}` | Get single printer details |
| GET | `/api/v1/templates` | List available templates |
| GET | `/api/v1/templates/{name}` | Get template details |
| POST | `/api/v1/templates` | Create new template (JSON body) |
| PUT | `/api/v1/templates/{name}` | Update existing template (JSON body) |
| POST | `/api/v1/print/{template_name}` | Submit print job |
| GET | `/api/v1/jobs/{job_id}` | Get print job status |
| POST | `/api/v1/bridge/register` | Register bridge daemon |
| GET | `/api/v1/bridge/{name}/job` | Daemon polls for pending job |
| POST | `/api/v1/bridge/{name}/result` | Daemon reports job result |
| POST | `/api/v1/bridge/{name}/status` | Daemon reports printer status |

## Printer Commands Reference

### ZPL (Zebra Programming Language)
- `~HS` - Host status query (healthcheck)
- `~HI` - Host identification (model info)
- `^XA` / `^XZ` - Label start/end
- `^FO` - Field origin (position)
- `^FD` / `^FS` - Field data start/end
- `^CF` - Change font
- `^A0` - Scalable font

### EPL2 (Eltron Programming Language)
- `UQ` - Status query (healthcheck, returns model info)
- `N` - Clear image buffer
- `A` - ASCII text: `A x,y,rotation,font,h_mult,v_mult,reverse,"data"`
- `B` - Barcode: `B x,y,rotation,type,narrow,wide,height,print_human,"data"`
- `LO` - Line/filled rectangle: `LO x,y,width,height`
- `GW` - Graphics write: `GW x,y,bytes_per_row,height,<binary>` (0 bit = black, 1 bit = white)
- `P` - Print label (e.g., `P1` for 1 copy, `P3` for 3)

### P-Touch PTCBP (Brother Raster Protocol)
- Print head: 128 pixels wide (16 bytes/line), 180 DPI
- `ESC @` - Reset printer
- `ESC i a 0x01` - Enter raster mode
- `ESC i S` - Request status (returns 32 bytes)
- `ESC i z` - Print info (media width, raster line count)
- `ESC i M` - Mode (auto-cut flag in bit 6)
- `ESC i K` - Advanced mode (`0x08` = no chain/feed out, `0x00` = chain/hold)
- `ESC i d` - Feed margin (14 dots with auto-cut, 0 without)
- `M 0x02` / `M 0x00` - TIFF compression on/off
- `G <len_le16> <data>` - Compressed raster line
- `g <len_le16> <data>` - Uncompressed raster line
- `Z` - Blank raster line
- `0x1A` (SUB) - Print and feed

### P-Touch tape margins (128-pin head)

Every raster row is always exactly 16 bytes regardless of tape width; narrow
tape means zeroing the unused margin pins. Values from the ptouch-bridge
interface spec, §4:

| Tape | Left margin pins | Print pins | Right margin pins |
|------|------------------|------------|-------------------|
| 6 mm | 48 | 32 | 48 |
| 9 mm | 39 | 50 | 39 |
| 12 mm | 29 | 70 | 29 |
| 18 mm | 8 | 112 | 8 |
| 24 mm | 0 | 128 | 0 |

### P-Touch single-label geometry

Single-label templates are authored portrait: **x is the tape width axis**
(so `dimensions.width_mm` matches `ptouch_tape_width_mm`) and **y is the tape
feed axis**, cropped to content. `image_to_raster_rows` rotates that 90 degrees
CCW into the same layout a batch strip already uses - width = feed,
height = tape width - and both paths then share one column-by-column
rasteriser.

Two invariants that are easy to break, and are covered by
`TestSingleLabelOrientation`:

- The rotation must be a **pure rotation**. Combining it with a mirror is a
  reflection and prints every glyph back to front.
- Row count follows the **feed** extent and set pins must stay inside the
  tape's printable window. Writing the feed extent to the print head axis
  transposes the label and silently clips it, since the hardware discards
  content outside the printable pins.

### P-Touch raster geometry invariants

Both converter paths scale label art to fit the tape's printable pin window.
Two invariants there have each been broken once and are now covered by
`TestBatchAspectRatio` and `TestSingleLabelOrientation`:

- **Scale both axes.** Fitting the tape axis to the printable window while
  leaving the feed axis at 1:1 distorts every label by the ratio between
  them - 63 px to 50 pins is a visible 1.26x lengthwise stretch on 9 mm tape.
- **Never resample with NEAREST.** Label art is mostly thin features, and
  point-sampling drops anything narrower than the sampling stride: a 1 px cut
  line disappears outright. Use `_resize_preserving_ink`, which area-averages
  ink coverage and keeps any pixel above `INK_COVERAGE_THRESHOLD`.

Note that a 1 px cut line is one raster row = 0.14 mm on tape at 180 dpi, so
`cut_lines: true` is a cutting guide rather than a visible divider.

### P-Touch transports

Three independent transports, all `type: ptouch`, selected by connection type:

| Connection | Class | Output format | Notes |
|------------|-------|---------------|-------|
| `usb` | `PTouchPrinter` | `ptouch` | Local PyUSB, full PTCBP command stream |
| `bridge` | `BridgePTouchPrinter` | `ptouch` | Remote daemon long-polls for jobs |
| `usb_bridge` | `PTouchNetPrinter` | `ptouch_raw` | ESP32-P4 labelable-usb board over HTTP |

`BasePrinter.output_format` decides which format the image engine renders.
It defaults to the printer type; `PTouchNetPrinter` overrides it to
`ptouch_raw`, which emits bare concatenated 16-byte raster rows with no Z/G/g
framing, no compression and no commands (row count is `len(data) // 16`).

**labelable-usb P-Touch specifics (the old ptouch-bridge firmware behaves the same):**
- `GET /status` is unauthenticated; `POST /print` needs `Authorization: Bearer`.
- Ready iff `usb_connected && state != "printing" && errors == []`. Not
  `state == "idle"`: see "ESP32-P4 bridge devices" below.
- Status shape varies: `media_width_mm`, `media_type` and `tape_color_id` are
  `null` before the first successful printer poll (labelable-usb; the old
  firmware **omitted** `media_type`/`tape_color_id` entirely). Both are
  handled.
- `202` is admission only, not completion. The transport polls `/status` until
  the state leaves `printing` and `jobs_printed`/`jobs_failed` moves.
- Single job per printer, no queue. `409` (busy) and `503` (not connected) are
  retried with bounded backoff; `400`/`401`/`413`/`500` fail immediately; `422`
  is a tape width mismatch.
- Tape width: the transport declares the *loaded* width, so the device's own
  `422` check never fires. Instead `print_raw` refuses rows with ink outside
  the loaded tape's printable pin window (`ink_outside_tape`), i.e. a template
  made for wider tape, which would otherwise print clipped and report success.
  A narrower template fits and is allowed. `force: true` skips the check.
- Print options are compiled into the firmware (auto-cut on, chain-print off,
  14-dot margin), so `ptouch_auto_cut` / `ptouch_chain_print` are ignored on
  this transport and a warning is logged when a template sets them.
  `ptouch_margin_mm` still applies - it is baked into the image during cropping.

### ESP32-P4 labelable-usb bridge

One firmware/board (`labelable-usb`) replaces the older single-printer
`ptouch-bridge` and `zebra-bridge` devices: it drives up to 1 P-Touch, 3 ZPL
and 3 EPL2 printers through a hub. Every endpoint takes `?printer=<id>`
(ids look like `ptouch-<serial>`, `zpl-<serial>`, `epl-<serial>`; a printer
without a serial gets `<kind>-port<path>`). API contract:
`labelable-usb/docs/http-api.md`.

Connection type `usb_bridge` (`UsbBridgeConnection`) is allowed for printer
`type` ptouch, zpl and epl2, and the type selects the class:

| Printer type | Class | Body of `POST /print` |
|--------------|-------|-----------------------|
| `ptouch` | `PTouchNetPrinter` | JSON raster rows (`ptouch_raw`) |
| `zpl` | `ZebraNetPrinter` | raw ZPL, `application/zpl` |
| `epl2` | `EPL2NetPrinter` | raw EPL2, `application/epl` |

Token: `connection.token`, then `LABELABLE_USB_BRIDGE_TOKEN`, then (aliases
only) the alias's old variable.

**Deprecated aliases.** `ptouch_bridge` and `zebra_bridge` still load. A
`PrinterConfig` before-validator rewrites them into `usb_bridge` (logging a
deprecation warning once per alias), keeps their old restriction to
`ptouch` / `zpl`, and remembers the old token variable
(`LABELABLE_PTOUCH_BRIDGE_TOKEN` / `LABELABLE_ZEBRA_BRIDGE_TOKEN`) as the last
token fallback. There is no separate code path. The old firmwares ignore
`?printer=`, so `usb_bridge` with `printer` unset also works against them.

**`printer` unset.** `GET /status` then returns the board summary
(`{"device", "printers": [...]}`). `HTTPBridgePrinter` picks the only printer
of its kind (preferring connected ones) from it; with none or several it logs a
warning and reads offline. Set `printer:` to be explicit. `GET /config`
requires a printer, so it uses the `id` that `/status` reported.

`PTouchNetPrinter`, `ZebraNetPrinter` and `EPL2NetPrinter` all subclass
`HTTPBridgePrinter` (`printers/http_bridge.py`), which owns the session,
`GET /status`, the `POST /print` retry loop, completion polling and the
throttled `GET /config` read (`refresh_details()`). Subclasses supply the
payload, the readiness rule, and how status maps onto `model_info`/`errors`.

**Error mapping for `POST /print`:** `409` (busy) and `503 printer not
connected` are retried; `503 printer not ready` (a fault, or not answering
`~HS`/`UQ`) fails immediately because it needs a person; `404 unknown
printer` and `400 printer parameter required` fail immediately with a message
telling the user to set `printer:` in the connection config.

**`state == "error"` is not "offline".** The firmware sets it when a job
fails and keeps it until the next job *starts*, so it describes the last job,
not the printer. A readiness rule that requires `"idle"` wedges the queue
after one failure: the printer reads offline, the queue re-queues every job
instead of submitting it, and nothing ever starts the job that would clear
the state. All three transports test for `state != "printing"` instead.

Per-kind status fields are always present, `null` until known. Also
reported: `id`, `kind` (a mismatch with the configured type reads offline),
`serial`, `usb` (`usb.pid` replaces the old `printer.usb_pid`) and
`status_age_s`.

### Zebra ZPL over the bridge

Rendered as plain `zpl` - jinja and image templates work unchanged.

- `POST /print` body is the raw ZPL with `Content-Type: application/zpl`,
  sent byte for byte. The firmware filters nothing.
- Ready iff `usb_connected && state != "printing" && media != null &&
  errors == []`. `media == null` while connected means the printer isn't
  answering `~HS`, usually because it is in EPL mode (the firmware would then
  report it as an `epl-` printer).
- Completion is decided by the device (`~HS` drain), so `completion_timeout_s`
  (default 330 s) must exceed the firmware's `CONFIG_LU_ZPL_JOB_TIMEOUT_S`
  (300 s). A failed job reports the device's `last_failure` (e.g. `fault:
  paper_out`); the device has already cancelled it with `~JA`.
- Quantity: `^PQ` in the data is sent once. Otherwise the copies are joined
  into a single job (the device accepts several formats per job) while they
  fit in 1 MB, else one job per copy.
- `printer.dpi` comes from `~HI`. `dpi_mismatch_warning()` logs a warning when
  an image template's `dpi` doesn't match (a 203 dpi template prints at 68%
  on a 300 dpi GX430t). Jinja templates are in dots and aren't checked.
- Printer settings: `GET /config` (bearer token) returns the `^HH`
  configuration label text. `refresh_details()` reads it from the queue worker
  between jobs, at most every 10 minutes and again after each job (a job can
  change stored settings such as `^PW`), never while printing - each read
  holds the printer's USB link for up to ~4 s. A 404 (older firmware) or 400
  stops further reads. The parsed values feed `printer.details`, shown on the
  Printers page and returned as `details` by the REST and MCP printer listings.

### Zebra EPL2 over the bridge

`EPL2NetPrinter`, `type: epl2`, rendered as plain `epl2`.

- `POST /print` body is raw EPL2 with `Content-Type: application/epl`.
- Completion: the firmware sends `UQ` after the job and waits for the reply
  (EPL2 runs commands in order), so there is no `~HS`. A printer stopped on a
  fault stops answering, shown as `not_responding` in `errors`.
  `completion_timeout_s` defaults to 150 s, above the firmware's
  `CONFIG_LU_EPL_JOB_TIMEOUT_S` (120 s). The firmware's EPL path is
  unverified on hardware.
- Ready iff `usb_connected && state != "printing" && media != null &&
  errors == []`. Model info and `dpi` come from `printer.firmware` /
  `printer.dpi`.
- Quantity: a `P<n>` command with n > 1 on its own line is sent once (same
  rule as `EPL2Printer`, shared via `epl2_native_quantity`). Otherwise the
  copies are joined into one job (each starts with `N`, which clears the
  buffer) while they fit in 1 MB, else one job per copy.
- `GET /config` returns the parsed `UQ` fields; throttled exactly like ZPL.

## CLI Tools

### labelable-render

Preview image templates without a printer:

```bash
# Basic usage
uv run labelable-render templates/my-template.yaml -o preview.png

# With field values
uv run labelable-render templates/jar-label.yaml \
  -d title="Honey" \
  -d code="HONEY-001" \
  -o preview.png

# With JSON data file
uv run labelable-render templates/jar-label.yaml \
  --json data.json \
  -o preview.png

# Output as ZPL/EPL2 instead of PNG
uv run labelable-render templates/jar-label.yaml \
  --format zpl \
  -d title="Test" \
  -o output.zpl

# Download missing Google Fonts automatically
uv run labelable-render templates/my-template.yaml \
  --download-fonts \
  -o preview.png
```

### labelable-ptouch

Query status and print labels on Brother P-Touch USB printers:

```bash
# Query printer status
uv run labelable-ptouch status

# Print a label
uv run labelable-ptouch print templates/ptouch-label.yaml -d title="Hello"

# Preview (save cropped PNG instead of printing)
uv run labelable-ptouch print templates/ptouch-label.yaml -d title="Hello" --preview preview.png

# Dump raw raster bytes for debugging
uv run labelable-ptouch print templates/ptouch-label.yaml -d title="Hello" --dump raw.bin

# Batch print from inline list (newline-escaped)
uv run labelable-ptouch print templates/heatshrink-signals.yaml -d signals="GND\nVCC\nSDA\nSCL"

# Batch print from file (one item per line)
uv run labelable-ptouch print templates/heatshrink-signals.yaml --list-file signals=signals.txt

# Use custom USB vendor/product IDs
uv run labelable-ptouch status --vid 0x04F9 --pid 0x20AF
```

### labelable-bridge

Bridge daemon for remote P-Touch USB printers. Runs on a machine (e.g., Raspberry Pi Zero W) with the USB printer attached and relays print jobs from a remote Labelable server.

```bash
# Basic usage (--url is required)
uv run labelable-bridge --url http://192.168.1.10:7979 --name rpi-ptouch

# Custom USB vendor/product IDs
uv run labelable-bridge --url http://labelable:7979 --vid 0x04F9 --pid 0x20AF

# Serial number override (when USB device has no serial)
uv run labelable-bridge --url http://labelable:7979 --serial MY-SERIAL-001

# Verbose logging
uv run labelable-bridge --url http://labelable:7979 --name rpi-ptouch -v

# Server with api_key set (or export LABELABLE_API_KEY)
uv run labelable-bridge --url http://labelable:7979 --api-key your-secret-key
```

**How it works:**
1. Finds the USB P-Touch printer and reads its serial number (or uses `--serial` fallback)
2. Registers with Labelable via `POST /api/v1/bridge/register`
3. Polls for jobs every 2s (`GET /bridge/{name}/job`), reports status every 15s. Each job carries an `X-Job-Id` header that the daemon echoes in its result, so a late result (after the server's 60 s job timeout) is ignored rather than credited to the next job
4. All communication is outbound - no ports need to be opened on the bridge machine
5. If the USB printer powers off or is replugged, the failed job is reported and the daemon reconnects on the next status report or job

**Status reporting:**
The daemon reports extended printer status including `media_kind`, `tape_colour`, `text_colour`, `low_battery`, and `errors` list to the server on each status interval.

**RPi deployment:**
```bash
uv tool install "labelable[bridge] @ git+https://github.com/ozonejunkieau/labelable"
labelable-bridge --url http://ha-host:7979 --name rpi-ptouch
```

## Font Management

The image engine searches for fonts in this order:
1. Font manifest (maps font names to files based on TTF metadata)
2. Custom paths (from template `font_paths` or app config)
3. System fonts
4. PIL default font (fallback)

### Google Fonts

Enable automatic downloading in config:
```yaml
download_google_fonts: true
fonts_dir: ./fonts  # Where to save downloaded fonts
```

Or use the CLI flag `--download-fonts`.

Fonts are downloaded on-demand when a template references a font not found locally. A manifest file (`fonts/.font-manifest.json`) caches font metadata for fast lookup.

## Type Checking

This project uses [basedpyright](https://github.com/DetachHead/basedpyright) for static type checking:

```bash
uv run basedpyright src/
```

Configuration is in `pyproject.toml` under `[tool.basedpyright]`.

## Adding a New Printer Type

1. Create `src/labelable/printers/newtype.py`
2. Inherit from `BasePrinter`
3. Implement all abstract methods (connect, disconnect, is_online, print_raw)
4. Add to `PrinterType` enum in `models/printer.py`
5. Register in printer factory in `printers/__init__.py`

## Adding a New Template Engine

1. Create `src/labelable/templates/newengine.py`
2. Inherit from `BaseTemplateEngine`
3. Implement `render(template, context) -> bytes`
4. Register in engine factory

## Claude Code skill

`skill/SKILL.md` (with `skill/references/`) teaches Claude Code to print project, component, storage and crate
labels through the MCP server. It is symlinked into `~/.claude/skills/labelable`. Keep it in step with the MCP
tool list and the templates in `templates/`.

## Release Process

Releases are cut by `scripts/release.py` (`just release X.Y.Z`). Do not tag or bump by hand.

1. **Merge the work into `main`** (fast-forward) and make sure `main` is up to date with `origin/main`.
2. **Add the changelog section.** Edit `labelable/CHANGELOG.md` (the add-on changelog, shown in HA):
   a `## X.Y.Z` heading at the top with `- ` bullets, concise and user-focused. Mark breaking changes
   `**Breaking: ...**` and say what the user must do before upgrading. Commit it.
3. **Run `just release X.Y.Z`.** The script:
   - refuses unless on a clean, up-to-date `main` with no existing `vX.Y.Z` tag and a CHANGELOG section;
   - bumps the four version files if needed (`pyproject.toml`, `src/labelable/__init__.py`,
     `labelable/config.yaml`, `custom_components/zebra_printer/manifest.json`; Python files get the PEP 440
     spelling, e.g. `0.9.0rc1`) and runs `uv lock`;
   - runs ruff check, ruff format --check, basedpyright and pytest;
   - commits `chore(release): bump version to X.Y.Z`, creates an annotated tag `vX.Y.Z`, and asks you to
     type the version to confirm (`--yes` skips this; `--no-push` stops after tagging);
   - pushes **the tag first**, waits for the Release workflow to pass, and **only then pushes `main`**.
     The HA add-on store reads the version from `labelable/config.yaml` on `main`, so `main` must not
     offer a version whose images are not built yet.
4. **The Release workflow** (`.github/workflows/release.yaml`, on `v*` tags) runs `scripts/release.py check`
   against the tag, builds the Docker image and the amd64/aarch64 add-on images to GHCR, then publishes the
   GitHub release with the CHANGELOG section as its notes (a `-suffix` version is marked pre-release).

If the workflow fails, `main` has not been pushed and no HA user is offered the release. Fix on `main`,
delete the tag (`git tag -d vX.Y.Z && git push origin :refs/tags/vX.Y.Z`) and release again.

`scripts/pre-commit` (symlink it into `.git/hooks/`) also refuses commits whose four versions disagree.

## Home Assistant Ingress

The UI must work both directly and via HA Ingress proxy. Key considerations:

### URL Handling
- HA Ingress sets `X-Ingress-Path` header with the proxy prefix. It is only trusted from
  `ingress_trusted_proxies` on the ingress port (see "Access control")
- `IngressPathMiddleware` in `app.py` sets ASGI `root_path` from this header
- FastUI needs two meta tags for correct URL handling:
  - `fastui:APIRootUrl` - Base URL for API calls (e.g., `/api/hassio_ingress/<token>/api`)
  - `fastui:APIPathStrip` - Prefix to strip from browser path before appending to APIRootUrl
- Form `submit_url` must include full path since FastUI's `useRequest()` doesn't transform URLs

### Testing Ingress Changes
1. Update version, commit, tag, and push
2. Wait for GitHub Actions build to complete
3. Update add-on in Home Assistant
4. Test both navigation and form submission via HA sidebar
