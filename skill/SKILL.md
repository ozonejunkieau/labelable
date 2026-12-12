---
name: labelable
description: Print and preview labels on the user's label printers through the labelable MCP server - project labels, project component labels (bags and containers), storage tray (STT) and storage crate (STC) labels. Use when the user asks to print, reprint or preview a label for a project (PRJnnnn), a part or component, a storage tray or crate, or asks what label templates or printers are available. Printing is a physical side effect, so always preview and confirm first.
---

# Printing labels with labelable

Labelable is the user's label-printing server (FastAPI, usually a Home Assistant add-on). Claude Code reaches it
through its MCP server at `/mcp`. This skill covers when to print, which template to use, where the data comes from,
and the confirm-before-print rule.

## 1. When to use

- "Print a label for PRJ0005", "label this bag of M3 bolts for the antenna project", "print a tray label for STT000C",
  "print labels for every tray in the garage".
- "What label templates / printers do I have?", "Is the label printer online?", "Did that label print?"

Do not use it to invent label designs unless asked. Templates live in the labelable repo's `templates/` and the
MCP server does not let you change them unless the user has switched on `mcp_allow_template_writes`.

If the `labelable` tools are not available, the server is not registered. Show the user the registration command in
section 7 and stop; don't register it yourself.

## 2. MCP tools

| Tool | Use |
|---|---|
| `list_printers` | Printer names, online state, queue size, errors |
| `list_templates` | Template names, fields (with `required`), `supported_printers` |
| `get_template` | Full config for one template |
| `preview_label(template_name, data, printer?)` | Renders **without printing**. Image templates return a PNG; text templates return the printer commands. Safe to call freely |
| `print_label(template_name, data, printer?, quantity=1)` | **Prints a physical label** |
| `get_job_status(job_id)` | `pending`, `printing`, `completed`, `failed` or `expired`. Jobs live in memory and vanish on a server restart |
| `create_template`, `update_template` | Only present if the server enables template writes. Do not use unless the user asks |

Failures come back as MCP errors (`isError`), with the reason in the text: unknown template, a missing required
field, a printer that does not support the template, bad quantity.

`print_label` returns `printer_online` and `queued`. If `queued` is true the printer was offline: the label has not
printed and will print when the printer returns (jobs expire after about 5 minutes by default). Tell the user that
plainly, don't say "printed".

## 3. Templates

`supported_printers` in a template names **printers** (as listed by `list_printers`), so the printer is chosen by
the template. Omit `printer` to let the server pick the first compatible one. Always check the real field list with
`list_templates`; the table is the expected shape.

| Template | Label | Required fields | Optional |
|---|---|---|---|
| `project-label` | Project label, 73x20 mm, QR + barcode | `name`, `project_id` (`PRJ0005`), `uuid` | `description` (wraps) |
| `project-component` | Small part label for bags/containers, 40x15 mm | `name`, `project_id`, `uuid` | `description` (accepted but **not printed** on this label) |
| `storage-tray` | Storage tray label, 73x20 mm, QR + barcode | `name`, `storage_id` (`STT000A`), `uuid` | `description` |
| `storage-crate` | Storage crate label, 73x20 mm, QR + barcode | `name`, `storage_id` (`STC000B`), `uuid` | `description` |

Crates are storage, not projects: a crate always gets `storage-crate`, never `project-label`, even if it holds one
project's parts. Storage IDs are `ST` + `T` (tray) or `C` (crate) + 4 uppercase **hex** digits, in one sequence shared
by trays and crates (`STT0009`, `STC000A`, `STT000B`); the letter only says which template.

- `uuid` is what the QR code encodes (it links back to the note in Obsidian). It must be the real uuid from the
  register, never made up and never reformatted. A wrong value gives a label that scans to nothing.
- `project_id` / `storage_id` are immutable identifiers. Copy them exactly.
- Keep `name` short (it auto-scales but is one line on the 73 mm labels). On `project-label`, `description` wraps to
  about two lines; on the storage labels it is **one line** that shrinks to fit, so keep it to about 3-6 words.
- More detail on each template: [references/templates.md](references/templates.md).

## 4. Getting the data

**Projects** come from the user's project-register skill:

```bash
python3 ~/.claude/skills/project-register/scripts/pm.py find PRJ0005
python3 ~/.claude/skills/project-register/scripts/pm.py find "antenna mast"   # by name, repo or path
python3 ~/.claude/skills/project-register/scripts/pm.py find --cwd             # project for the current repo
```

It prints JSON with the project's `id`, `name`, `description`, `uuid` and more. Map them as:
`name` -> `name`, `id` -> `project_id`, `description` -> `description`, `uuid` -> `uuid`.

- If `find` returns several matches, show them and ask which one. If none, say so; do not guess an ID.
- If the project has no `uuid`, don't print (the QR would be empty); tell the user to give it one in Obsidian.
- A project listed only by ID (flagged `no-ai`) has no usable data. Say so and carry on without it. Do not read
  the note another way.
- Components: use the parent project's `id` and `uuid`; `name` is the part ("M3x10 bolts"), and put the quantity or
  spec in the name if it matters, because `project-component` does not print `description`.

**Storage labels** come from the same helper, which also knows trays and crates:

```bash
python3 ~/.claude/skills/project-register/scripts/pm.py find STT000C          # by ID
python3 ~/.claude/skills/project-register/scripts/pm.py find "modules"        # by name, location or contents
python3 ~/.claude/skills/project-register/scripts/pm.py scan --storage --json # everything, e.g. for a location
```

A storage result has `"kind": "tray"` or `"crate"`. Map `name` -> `name`, `id` -> `storage_id`, `description` ->
`description`, `uuid` -> `uuid`, and pick `storage-tray` or `storage-crate` from the kind (the ID's third letter).

- Same rules as projects: several matches, ask; no match, say so; no `uuid`, don't print; `no-ai`, carry on without it.
- `status: retired`: ask before printing (a retired tray usually shouldn't get a new label).
- `description` is the label's second line (a short summary like "M3 SHCS 6-20 mm"). If it is empty, print without it;
  don't fill it from the contents list unless the user asks.
- Never invent or reformat a storage ID (no decimal, no lowercase). If the user wants a new tray or crate, create it
  with the project-register skill first (it allocates the ID), then print.
- **By location** ("all the trays on garage shelf 2"): take the active items whose `location` matches from
  `scan --storage --json`, list them, preview each, and confirm the set once (rule 3).

## 5. Rules

1. **Always `preview_label` first, then confirm, then `print_label`.** Printing wastes a physical label and cannot be
   undone. Call `preview_label` with exactly the data you intend to print, show the user what it rendered (image
   or text) and the values (template, printer, quantity), and wait for an explicit yes. A yes to one label is not a
   yes to a different label or a larger quantity.
2. **Print exactly what was previewed.** If anything changes (name, quantity, printer), preview again.
3. **Quantity.** Default 1. The server accepts 1 to 100. Ask before printing more than 5 copies, and for a fixed
   quantity template the template's value overrides yours. Several different labels are separate `print_label`
   calls, each previewed and confirmed (or one preview per label, then one confirmation for the set).
4. **Never retry a print blindly.** If a print errors or the result is unclear, use `get_job_status` or
   `list_printers` before trying again, or you will print duplicates.
5. After printing, report the `job_id`, the printer, and whether it was queued (offline). Check `get_job_status`
   once if the user wants to know it finished.
6. Check `list_printers` first if the user asks about a problem; a printer with `errors` (head open, paper out)
   needs a person.

## 6. Typical flow

1. `pm.py find PRJ0005` -> project JSON.
2. `list_templates` if you need to confirm fields or the template choice.
3. `preview_label("project-label", {"name": ..., "project_id": "PRJ0005", "description": ..., "uuid": ...})`.
4. Show the preview, ask "Print 1 x project-label for PRJ0005 on zpl-printer?".
5. On yes: `print_label(...)` with the same data, then report the result.

## 7. Registering the server (done by the user, once)

Not something Claude does for them. The server needs `api_key` set in labelable's config, and `mcp_enabled: true`.
Put the key in an environment variable instead of the command line so it does not end up in shell history or
config files:

```bash
export LABELABLE_API_KEY='...'   # in the shell profile or a secrets manager

claude mcp add --transport http --scope user labelable https://<host>:7980/mcp \
  --header 'Authorization: Bearer ${LABELABLE_API_KEY}'
```

- Use **single quotes** so the shell leaves `${LABELABLE_API_KEY}` alone. Claude Code expands `${VAR}` in `headers`
  when it loads the config, so the key itself is never stored. (With double quotes the shell expands it and the
  secret lands in `~/.claude.json`.) If the variable is unset Claude Code warns and sends the literal text.
- Pick a variable name of your own. Names Claude Code treats as credentials (`ANTHROPIC_API_KEY`, `NPM_TOKEN` and
  similar) read as empty in remote headers.
- `<host>` is the Home Assistant host. Port 7980 is the HTTPS port and needs the add-on's `ssl` option and the port
  mapped. Plain HTTP on 7979 also works on a trusted LAN (`http://<host>:7979/mcp`) if HTTP is not blocked by the
  add-on's dual mode.
- Check with `claude mcp list`; the tools appear as `mcp__labelable__*`.
- The server also accepts `X-API-Key: <key>` instead of the `Authorization` header.
