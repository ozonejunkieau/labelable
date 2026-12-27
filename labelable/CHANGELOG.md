# Changelog

## 0.8.2

- The Labelable sidebar panel is now shown to all Home Assistant users, not only administrators, so anyone in the household can print labels
- Updated dependencies to their latest versions, including FastAPI, Starlette, Uvicorn, mcp 2.4 and qrcode 8.3

## 0.8.1

- Fix: a field sent as `null` (such as an empty description from an Obsidian property) printed the text "None". It now counts as not provided: optional fields use their default or stay blank, and a required field reports that it is missing
- MCP: the server now reports its version to clients (it was blank)

## 0.8.0

- **Breaking: MCP now needs `api_key`.** `/mcp` requires the same key as the REST API (`Authorization: Bearer <key>` or `X-API-Key`) and answers 401 without it. With `mcp_enabled: true` and no `api_key`, MCP is not started and an error is logged. **If you use MCP, add `api_key` to your config before upgrading**, then update any MCP client to send the key
- **Breaking: template writes over MCP are off by default.** `create_template` and `update_template` are only available when you set `mcp_allow_template_writes: true`
- Security: the `X-Ingress-Path` header is now only trusted from the Home Assistant ingress proxy (`ingress_trusted_proxies`, default `172.30.32.2`) on the ingress port. Before, any client could send it to skip the API key. Sidebar access through Ingress is unchanged; direct requests carrying the header now need the key
- Security: when `api_key` is set, the web UI's print, preview and reload-templates actions need it too (the sidebar is unaffected)
- MCP: new `preview_label` tool (a PNG for image templates, the rendered commands for text templates) and `get_job_status`. `print_label` now says when the printer is offline and the label is only queued. Tool failures are reported as MCP errors
- Updated all dependencies to their latest versions, including Pillow 13, pytest 9 and mcp 2.3

## 0.7.0

- Support for the new labelable-usb board firmware: one ESP32-P4 board drives up to one P-Touch, three Zebra ZPL and three Zebra EPL2 printers through a USB hub. Use connection type `usb_bridge` and set `printer:` to the id the board lists at `GET /status` (e.g. `zpl-31J10330054`). It replaces the single-printer ptouch-bridge and zebra-bridge firmwares
- Zebra EPL2 printers (such as the LP2844) can now be used over the bridge, with status, printer settings on the Printers page, and print completion
- `ptouch_bridge` and `zebra_bridge` connections still work, but are deprecated: switch them to `usb_bridge`. Add `printer:` once a board has more than one printer of the same kind. The token can also come from `LABELABLE_USB_BRIDGE_TOKEN`

## 0.6.0

- **Breaking for pip/uv installs (not the add-on):** the Python package is split into a core template engine and extras. Install `labelable[server]` for the API and web UI, or `labelable[bridge]` for `labelable-bridge` / `labelable-ptouch`. Raspberry Pi bridge installs must be reinstalled with `uv tool install "labelable[bridge] @ git+https://github.com/ozonejunkieau/labelable"`. The add-on and Docker image are unaffected
- Colour e-paper displays: give an image template a `palette` (`bw`, `bwr`, `bwy`, `bwry`, `spectra6`, or your own colours) and it renders to an indexed PNG for 2-6 colour panels. Text, barcodes and backgrounds take palette colours
- New `image` element for pictures and logos, dithered to the template's colours (or to black and white on thermal labels). Optional `measured_rgb` per ink calibrates the dithering to how the panel really looks
- New `rect` element: filled or outlined boxes with rounded corners, e.g. a coloured header bar behind white text
- New `vertical_align_to_ink` option on text elements: centres text by its visible glyphs. Without it text sits slightly low and can spill out of its box; it is off by default so existing labels print unchanged
- Use Labelable as a Python library: `ImageTemplateEngine.render_image()` renders a template straight to an image. `labelable-render --format device-png` does the same from the command line
- The add-on and Docker image no longer download development tools each time they start, and now start without internet access

## 0.5.3

- Add `print_width_mm` to image templates: sets the ZPL print width (`^PW`) so the printer's stored width can no longer clip the right-hand side of a label
- Zebra network bridge: show the printer's stored settings (print width, label length, print mode, darkness, offsets, cutter, head usage and more) on the Printers page, read from the bridge's new `GET /config` endpoint. Also returned as `details` by the REST API and MCP. Needs zebra-bridge firmware with `/config`
- Refresh the web UI to match Home Assistant's look: HA colours and typography in light and dark mode, printer cards with status pills, template cards with size and printer chips, and a tidier print form

## 0.5.2

- Cloudflare Queue: log each message as it is processed (message ID, attempt count, event type), so an idle consumer can be told apart from one silently retrying
- Security: render Jinja templates in a sandbox. Templates can be created over the REST API and MCP, and an unsandboxed template could run arbitrary code inside the add-on
- Document that the API key is a partial control (README "Security"): it can be bypassed with an `X-Ingress-Path` header and does not cover the web UI's print routes or MCP. Keep ports 7979/7980 on a trusted network
- Fix SSL (dual HTTP+HTTPS) mode starting everything twice: two workers per printer contending for one connection and a second Cloudflare consumer bound to stale templates
- Fix EPL2 image labels and non-ASCII text corrupted over the Home Assistant transport. The `zebra_printer` integration's `print_raw` now accepts `data_b64` for exact bytes, and Labelable uses it; update the integration alongside the add-on
- Fix batch labels printed from the web UI collapsing into one label after preview
- Fix web UI form handling: a checkbox defaulting to on could not be switched off, a blank number field failed to render, and a blank quantity caused a server error. Quantity is now limited to 1-100, and a printer the template doesn't support is rejected
- Add a job page: after Print, the web UI shows the job's status, any error and the values printed. Previously the confirmation was invisible after a preview, inviting a second click
- ESP32 bridge printers: a busy printer no longer shows as offline, a dropped connection is retried without risking a duplicate print, large jobs are no longer cut off by the request timeout, and a fault appearing after a job finished no longer fails that job
- P-Touch network bridge: refuse a label made for wider tape than is loaded, which used to print clipped and report success (`force: true` skips the check)
- Quantity is applied the same way everywhere: a template's fixed quantity wins over REST, MCP and Cloudflare requests too, requests must ask for 1-100 copies, and Cloudflare messages can set `quantity`
- Cloudflare queue: messages for an offline printer are retried after `retry_delay_seconds` (default 60) instead of immediately, which spun the consumer and exhausted Cloudflare's retries in seconds; a message naming a printer that can't print its template is discarded; and the consumer survives unexpected errors instead of stopping silently
- Print queue: jobs keep their order through a printer outage, and finished jobs are kept for an hour (up to 1000) instead of forever
- Printer status: status no longer reads "Unknown" for half of every minute; the printers page shows each printer's connection and why it is offline, and its Refresh button works; the print form shows every compatible printer's status; REST and MCP report each printer's model and faults
- Status checks from the web UI, REST, MCP and the Cloudflare queue use the cached status instead of probing the printer on every request, which collided with the worker on TCP printers and blocked on offline ones
- Serial printers: a status check returns as soon as the reply is complete instead of always waiting 5 s
- A failed status check now closes the printer connection instead of leaking it
- EPL2: image labels no longer get a black line down the right edge, and label text like "Part P20" is no longer mistaken for a quantity command
- Templates with `font_paths` no longer make every later template lose its fonts
- Templates over the API: an update can't rename a template, writes back to the file it came from, and create refuses to overwrite a file that failed to load; image templates are checked for missing fonts as at startup
- Config: printer type/connection combinations that can't work, duplicate printer names and a healthcheck interval below 1 s are rejected at load
- Home Assistant integration: an ambiguous printer name is refused instead of matching the first printer containing it
- Add-on: MCP now works (its dependencies are installed), the `templates_dir` option takes effect, and the standalone Docker image includes the default font and DataMatrix library
- P-Touch bridge daemon: reconnects after the printer is power-cycled or replugged, supports `--api-key`, and a late job result is no longer credited to the next job
- Circular templates show their diameter instead of "0.0 x 0.0 mm"

## 0.5.1

- Add `zebra_bridge` connection type: Zebra GK/GX-series printers hosted by an ESP32-P4 network bridge (`zebra-bridge` firmware) over plain HTTP. `type: zpl` only; jinja and image templates work unchanged
- Fix P-Touch network bridge printers reading as offline forever after one failed job: the device reports `state: "error"` until the next job starts, and readiness required `"idle"`, so every later job was re-queued until it expired. A bridge is now ready whenever it is not printing and reports no errors
- Log a warning when an image template's `dpi` doesn't match the resolution a printer reports (currently the Zebra bridge), since a 203 dpi template prints at 68% on a 300 dpi printer
- Fix batch P-Touch labels printing stretched lengthways: the batch rasteriser scaled only the tape axis to the printable pin window and left the feed axis at 1:1, distorting every batch label by the ratio between them (1.26x on 9 mm tape). Both converter paths now preserve aspect ratio
- Fix thin features disappearing when a label is scaled to fit the tape: NEAREST resampling point-samples, so a 1 px cut line could fall between samples and vanish entirely. Downscaling now area-averages ink coverage and keeps any pixel above a 25% threshold, so thin lines survive as lines
- Fix the reload-templates button skipping font handling: it called `load_templates()` without `fonts_dir` or `download_google_fonts`, which silently disabled Google Fonts downloading *and* font validation, so a template with a missing font loaded anyway and rendered with the PIL fallback face instead of being skipped
- Add `scripts/raster-preview.py`, which decodes the exact bytes sent to a P-Touch printer back into a PNG (both `ptouch_raw` and the `ptouch` command stream, including PackBits)

## 0.5.0

- Add `ptouch_bridge` connection type: Brother P-Touch printers hosted by an ESP32-P4 network bridge (`ptouch-bridge` firmware) over plain HTTP
- Add `ptouch_raw` template output format emitting bare uncompressed 16-byte raster rows, for transports that build the printer command stream themselves
- Add `BasePrinter.output_format` so each transport chooses its own render format instead of the API deriving it from the printer type
- Fix 6 mm tape margin table (was 52/32/44, now 48/32/48 per the P-Touch 128-pin head spec) — 6 mm labels were printed off-centre
- Bearer token for the network bridge can be supplied via the `LABELABLE_PTOUCH_BRIDGE_TOKEN` environment variable
- Fix single-label P-Touch rasterisation: the feed extent was written to the print head axis and the tape extent to the feed axis, so labels printed transposed and anything longer than the tape was narrow was silently clipped into the non-printable margin
- Fix single-label P-Touch text printing mirrored: the image transform combined a 90 degree rotation with a horizontal mirror, which is a reflection rather than a rotation
- Single-label content is now centred in the tape's printable window instead of sitting flush against the low-pin edge
- Update all locked dependencies to their latest versions
- Migrate the MCP server to mcp 2.0 (`FastMCP` is replaced by `MCPServer`); the `mcp` requirement is now `>=2.0.0`

## 0.4.8

- Fix Cloudflare Queue consumer: normaliser no longer converts hyphens to underscores, so hyphenated template names (e.g. `project-label`) resolve correctly
- Fix Cloudflare Queue consumer: flatten `properties` from queue message into render context so image engine templates access fields by simple name
- Add Obsidian plugin (`obsidian/labelable-obsidian`) for publishing label jobs from note context menus via Cloudflare Queue
- Add `cloudflare_queue` section to `config.example.yaml`
- Gitignore `obsidian/labelable-obsidian/data.json` (contains API credentials)

## 0.4.7

- Add Cloudflare Queue consumer for receive-only queue-driven label printing
- `event_type` in queue messages maps to a template name; full message body available as template context
- Configurable via `cloudflare_queue:` in config.yaml or `LABELABLE_CF_API_TOKEN` env var

## 0.4.6

- Fix ingress middleware blocking HTTPS requests (only enforce on HTTP scheme)

## 0.4.5

- Add add-on configuration translations (field labels and descriptions)
- Expose HTTPS port 7980 in Dockerfile and add-on config

## 0.4.4

- Add dual HTTP+HTTPS mode for HA add-on
  - HTTP on port 7979 for HA Ingress (sidebar), restricted to requests with `X-Ingress-Path` header
  - HTTPS on port 7980 for external clients (enable port in add-on config)
  - Activated automatically when `ssl: true` is set

## 0.4.3

- Fix healthcheck/print interleaving on shared TCP socket
  - Suppress healthcheck commands while a print job is in progress
  - Skip redundant pre-print healthcheck when cached status is fresh
- Add auto-reconnect on stale TCP connections (handles idle timeout disconnects)
- Apply same fixes to both EPL2 and ZPL printer implementations

## 0.4.2

- Fix DataMatrix rendering in HA add-on (install `libdmtx-libs` instead of empty `libdmtx` meta-package)

## 0.4.1

- Fix EPL2 image converter bit polarity (0 bit = black, 1 bit = white per GW spec)
- Fix MCP server not responding (was mounted incorrectly as sub-app)
- Add MCP config example to `config.example.yaml`
- Add optional TLS/HTTPS support using Let's Encrypt certificates
  - Enable with `ssl: true` in add-on configuration
  - Auto-restart when certificate files change (for seamless renewal)
  - Non-HA usage: set `LABELABLE_SSL_CERTFILE` and `LABELABLE_SSL_KEYFILE` env vars
- Expand label creation skill with EPL2 examples, TCP debugging, and font tips
- Update API endpoint table and EPL2 command reference in docs
- Upgrade dependencies (fastapi, fonttools, pyjwt, ruff, yarl)

## 0.4.0

- Add MCP server for AI assistant integration (opt-in via `mcp_enabled: true`)
  - Tools: list_printers, list_templates, get_template, print_label, create_template, update_template
  - Streamable HTTP transport at `/mcp`, install with `uv sync --group mcp`
- Add template CRUD API endpoints
  - `POST /api/v1/templates` to create new templates (validates schema, writes YAML to disk)
  - `PUT /api/v1/templates/{name}` to update existing templates
- Template name validation and path traversal protection
- Written template files are set to 0644 permissions (no execute)

## 0.3.0

### Brother P-Touch Raster Printing
- Add P-Touch raster printing support for Brother USB label printers
  - PTCBP raster protocol with PackBits TIFF compression
  - Status querying (media width, tape type, errors, battery)
  - Auto-cut, chain print, and margin control
- Add batch label rendering for continuous tape
  - Column-by-column rasterizer for multi-label strips
  - Configurable alignment, cut lines, and padding
  - `list` field type for batch data input
- Add `labelable-ptouch` CLI for direct USB printing and status queries

### Bridge Daemon for Remote P-Touch Printers
- Add bridge daemon (`labelable-bridge`) for relay printing to remote USB printers
  - Long-polling architecture: daemon polls server for jobs, no inbound ports needed
  - Extended status reporting: media kind, tape/text colour, battery, errors
  - Auto re-registration on server restart
  - `--serial` fallback for USB devices without serial numbers
- Add bridge API endpoints for daemon registration, job polling, and status reporting
- Bridge printers appear alongside local printers in the UI

### Other Changes
- Add Code 128 linear barcode element for image templates
- Add `prefix` and `suffix` options to QR code, DataMatrix, and Code 128 elements
- Fix Google Fonts name extraction for acronyms (e.g., "PTSans" → "PT Sans")
- Remove server-side mDNS advertisement (no longer needed)
- Improve USB type hints in P-Touch printer (replace `Any` with proper PyUSB types)

## 0.2.1-dev4

- Fix preview page Print button not appearing
  - Use explicit Button component with form trigger
  - Completely hide the form (positioned off-screen)

## 0.2.1-dev3

- Improve preview page UX
  - Clean, focused layout with centered image
  - Back and Print buttons side by side
  - Hide form fields, show only Print button
  - Only show quantity when > 1
- Fix footer dark mode styling (proper background and text colors)

## 0.2.1-dev2

- Fix FastUI form serialization error on preview page
  - Remove invalid json_schema_extra that broke FastUI's JSON schema parsing

## 0.2.1-dev1

- Add image preview for labels using the image template engine
  - Preview page shows rendered PNG before printing
  - "Back to Form" and "Print" buttons on preview page
  - Auto-populated fields (datetime, user) handled correctly

## 0.2.0

### Image Template Engine
- Add visual element-based label rendering with PIL
- Support for rectangle and circular label shapes
- Text elements with word wrapping, auto-scaling, alignment, and circle-aware layout
- `line_spacing` property for controlling gap between wrapped text lines
- QR code generation via `qrcode` library
- DataMatrix barcode generation via `pylibdmtx`
- Label offset and darkness settings for printer calibration

### Google Fonts Support
- Auto-download fonts from Google Fonts when `download_google_fonts: true` in config
- Font manifest for fast lookup of downloaded fonts
- UI warning when templates are skipped due to missing fonts

### CLI Tools
- `labelable-render` command for previewing templates as PNG/ZPL/EPL2

### Zebra Printer HA Integration
- DPI sensor for printer resolution
- Calibrate Media and Feed Label button entities
- HACS discovery support via hacs.json
- Improved EPL2 protocol support and sensor availability

### Fixes
- Fix HA-connected printers showing offline
- Fix fonttools dependency for Alpine base images
- Fix reload_templates crash after refactoring

## 0.1.1-dev20

- Fix reload_templates crash (AttributeError on template.dimensions)

## 0.1.1-dev19

- Add UI warning when templates are skipped due to missing fonts
- Fix httpx dependency (move to main dependencies for Google Fonts download)

## 0.1.1-dev18

- Add line_spacing property for text elements (multiplier for line height in wrapped text)

## 0.1.1-dev17

- Fix fonttools dependency at runtime (configure index-strategy in pyproject.toml)
- Add CI job to build HA add-on image (catches dependency issues earlier)

## 0.1.1-dev16

- Fix fonttools dependency for HA Alpine base image (use PyPI fallback)
- Add hacs.json for HACS integration discovery

## 0.1.1-dev15

- Add image template engine for visual label rendering:
  - Text elements with word wrapping, auto-scaling, and alignment
  - QR code generation via `qrcode` library
  - DataMatrix barcode generation via `pylibdmtx`
  - Circle and rectangle label shapes
  - Circle-aware text wrapping for round labels
- Add Google Fonts auto-downloading for custom fonts
- Add `labelable-render` CLI for previewing templates as PNG
- Add label offset and darkness settings for printer calibration
- Add calibration templates for circular labels
- Add basedpyright type checking

## 0.1.1-dev14

- Add DPI (resolution) sensor for Zebra printers:
  - ZPL: Extracts from model string (e.g., "ZD420-300dpi") or queries via `! U1 getvar "head.resolution.in_dpi"`
  - EPL2: Always 203 DPI (hardware limitation)
- Add button entities for printer actions:
  - "Calibrate Media" - Triggers media sensor calibration
  - "Feed Label" - Feeds one label through the printer

## 0.1.1-dev13

- Fix HA-connected printers showing offline and not printing
  - Add `_is_online_ha()` method to query HA API for printer ready state
  - Falls back to checking language sensor exists if ready sensor not found
  - Fetches model info from HA sensor

## 0.1.1-dev12

- Improve language detection with proper if/elif/else and warning for unknown values
- Update auto-discovery documentation with detailed explanation

## 0.1.1-dev11

- Fix addon permissions for HA API access (enables auto-discovery)

## 0.1.1-dev10

- Add auto-discovery of zebra_printer HA integration devices:
  - Queries HA device registry for zebra_printer devices
  - Automatically configures printers when no printers section in config
  - Discovers all devices regardless of online status
  - Improved logging for debugging discovery issues
- Switch HA component versions to semver format (0.1.1-dev10 instead of 0.1.1.dev10)
- Pre-commit hook now validates both PEP 440 and semver version formats

## 0.1.1.dev9

- Fix sensor availability handling:
  - Static sensors (model, firmware, language) stay available always
  - Polled sensors (speed, darkness, dimensions, status) become unavailable when unreachable
  - Binary sensors (ready, head_open, etc.) become unavailable when unreachable
- Clean up dead code in EPL2 protocol parser

## 0.1.1.dev8

- Fix EPL2 response timing:
  - Add 0.5s delay after sending command before reading response
  - Read response in chunks to capture full multi-line UQ output
  - Fixes EPL2 sensors showing as Unknown or Unavailable

## 0.1.1.dev7

- Fix EPL2 sensor availability:
  - Enable print_speed, darkness, label_length, print_width sensors for EPL2
  - Enable ribbon_out binary sensor for EPL2 (uses rY/rN from I line)
  - Mark head_open, paper_out, paused as ZPL-only (EPL2 UQ doesn't provide these)

## 0.1.1.dev6

- Zebra Printer HA integration improvements:
  - Replace 'online' sensor with 'ready' sensor (shows error state, unavailable when unreachable)
  - Add 'language' sensor to report ZPL or EPL2 protocol type
  - Fix EPL2 status parsing for multi-line UQ response format
  - Add thermal transfer capability config option (auto-detect from model or manual checkbox)
  - Print method select only shown for printers configured with thermal transfer capability
- Unify version numbering across addon and custom component
- Pre-commit hook now validates manifest.json version consistency

## 0.1.1.dev5

- Add `last_checked` timestamp to printers API and UI
- Add `md5` Jinja filter for template hashing (e.g., `{{ name | md5 }}`)
- Add fixed quantity support in templates (`quantity: N` in YAML skips quantity input)
- Improve footer contrast with blue links instead of gray
- Enhanced reload templates page shows `supported_printers` for each template
- Add HA REST sensor documentation for monitoring printer status
- Add version consistency check to pre-commit hook

## 0.1.1.dev4

- Fix HA user detection to use correct headers (X-Remote-User-Id/Name/Display-Name)
- User field now falls back to HA display name if not in user_mapping
- Add pre-commit hook for lint and test enforcement

## 0.1.1.dev3

- Fix quantity doubling bug with smart detection in printer subclasses
  - ZPLPrinter detects ^PQ command and skips looping when present
  - EPL2Printer detects P command with quantity > 1 and skips looping when present
  - BasePrinter provides default loop behavior for templates without native quantity commands
- Add unit tests for printer quantity handling
- Add HA user ID debug display on home page (controlled by LABELABLE_SHOW_USER_DEBUG env var)

## 0.1.1.dev2

- Fix footer link contrast by overriding FastUI's .text-muted class

## 0.1.1.dev1

- Fix template validation to pass through built-in variables like `quantity`
- Add "Reload Templates" button to home page for reloading templates from disk
- Improve footer styling with better contrast and version link to GitHub

## 0.1.0

- Initial release
- FastAPI-based label printing API with FastUI web interface
- Support for Zebra ZPL and EPL2 thermal printers via TCP or serial connections
- Jinja2 template engine for dynamic label content
- YAML-based template and printer configuration
- In-memory print queue with offline queuing when printers unavailable
- Home Assistant add-on with ingress support for seamless sidebar integration
- User field auto-population from Home Assistant user context
- Dark mode support matching Home Assistant theme
- API key authentication for external API access
