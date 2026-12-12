# Label templates

Source of truth: `templates/*.yaml` in the labelable repo, and `get_template` / `list_templates` on the server.
All four are image templates, so `preview_label` returns a PNG.

## project-label

73 x 20 mm, 203 dpi, ZPL printer. Name (large, one line, auto-scaled), description (wrapped, small), the project ID
as text and a barcode, and a QR code of the `uuid`. Projects only: crates use storage-crate.

Fields: `name` (required), `project_id` (required, `PRJ0005`), `uuid` (required), `description` (optional).

## project-component

40 x 15 mm, 203 dpi, EPL2 printer (the small printer). For bags and containers of parts. Name wraps to two lines,
the project ID sits under it, QR code of the project `uuid` on the right. The `description` field is declared but
not drawn, so put anything that must appear in `name`.

Fields: `name` (required, e.g. "M3x10 bolts" or "100R 1% 0603"), `project_id` (required), `uuid` (required),
`description` (optional, not printed). Keep text short; the label is tiny.

## storage-tray

73 x 20 mm, ZPL printer, for storage trays (IDs `STT` + 4 hex digits, `STT000A`). Like project-label but with a
larger name and a **one-line** description that shrinks to fit (about 3-6 words; blank is fine). The ID and its
Code 128 barcode sit at the bottom, the QR code of the `uuid` on the right. Location is deliberately not printed.

Fields: `name` (required), `storage_id` (required, `STT...`), `uuid` (required, the storage note's uuid),
`description` (optional, a short summary such as "M3 brass inserts", not the contents list).

## storage-crate

As storage-tray, for crates (IDs `STC` + 4 hex digits; trays and crates share one number sequence). The older
`crate-label` template (70 x 20 mm, EPL2) is retired: don't use it if a server still lists it.

Fields: `name`, `storage_id` (`STC...`), `uuid` (all required), `description` (optional).

## Notes

- Every QR code encodes `https://mapper.somecloudthing.com/u/<uuid>`, the redirect-sync address that opens the
  note in Obsidian. Some older labels encode `mapper.somecloudthing.com/u/<uuid>` without `https://` (works where
  the scanner recognises it as a link), and the oldest `somecloudthing.com/qr/<uuid>`, which does not resolve.
- The ZPL templates print on `gx420t` with `print_width_mm`/`label_offset_*_mm` tuned to that printer; the server's
  copy of a template (`get_template`) is the source of truth, not the repo's `templates/` folder.

- Printer names come from the server's config; `supported_printers` in each template lists the ones that work.
  An unsupported printer is rejected with an error.
- The same templates are printed from Obsidian (right-click menu, via a Cloudflare Queue). Printing from Claude
  Code is the same label, so there is no need to use both for one label.
- `quantity` is added to the template context by the server; these four templates do not print it.
