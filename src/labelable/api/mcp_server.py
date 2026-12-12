"""MCP server exposing Labelable tools for AI assistants."""

import json
import logging
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from labelable import __version__
from labelable.api.template_crud import TemplateCRUDError, create_template_on_disk, update_template_on_disk
from labelable.models.template import TemplateConfig
from labelable.printing import PrintError, render_preview, select_printer, submit_print

logger = logging.getLogger(__name__)

# Module-level state (set by the app during startup)
_app_state: dict[str, Any] = {}


def _font_settings() -> dict[str, Any]:
    """Font settings for template create/update, as startup uses them."""
    return {
        "fonts_dir": _app_state.get("fonts_dir"),
        "download_google_fonts": _app_state.get("download_google_fonts", False),
    }


def set_app_state(
    printers: dict,
    templates: dict,
    queue: Any,
    jinja_engine: Any,
    image_engine: Any = None,
    api_key: str | None = None,
    templates_path: Path | None = None,
    fonts_dir: Path | None = None,
    download_google_fonts: bool = False,
) -> None:
    """Set application state references for the MCP tools."""
    _app_state["printers"] = printers
    _app_state["templates"] = templates
    _app_state["queue"] = queue
    _app_state["jinja_engine"] = jinja_engine
    _app_state["image_engine"] = image_engine
    _app_state["api_key"] = api_key
    _app_state["templates_path"] = templates_path
    _app_state["fonts_dir"] = fonts_dir
    _app_state["download_google_fonts"] = download_google_fonts


def _parse_template(template_json: str) -> TemplateConfig:
    try:
        data = json.loads(template_json)
    except json.JSONDecodeError as e:
        raise ToolError(f"Invalid JSON: {e}") from e
    try:
        return TemplateConfig.model_validate(data)
    except Exception as e:
        raise ToolError(f"Invalid template schema: {e}") from e


def create_mcp_server(allow_template_writes: bool = False) -> MCPServer:
    """Create and configure the MCP server with all tools.

    Statelessness is configured on the session manager in app.py rather than
    here - MCPServer takes no transport settings of its own.

    Tool failures raise ``ToolError``, which the SDK reports as an MCP error
    result (``isError: true``). ``create_template`` and ``update_template`` are
    only registered when ``allow_template_writes`` is true.
    """
    mcp = MCPServer("Labelable", version=__version__)

    @mcp.tool()
    async def list_printers() -> str:
        """List all configured printers with their status.

        Returns a JSON array of printer objects with name, type, online status, and queue size.
        """
        printers = _app_state.get("printers", {})
        queue = _app_state.get("queue")

        result = []
        for name, printer in printers.items():
            online = await printer.online_status()
            queue_size = queue.get_queue_size(name) if queue else 0
            errors = getattr(printer, "errors", None)
            details = getattr(printer, "details", None)
            last_checked = printer.last_checked
            result.append(
                {
                    "name": name,
                    "type": printer.config.type.value,
                    "online": online,
                    "queue_size": queue_size,
                    "model": printer.model_info if isinstance(printer.model_info, str) else None,
                    "errors": [str(e) for e in errors] if isinstance(errors, list) else [],
                    "details": {str(k): str(v) for k, v in details.items()} if isinstance(details, dict) else {},
                    "last_checked": last_checked.isoformat() if hasattr(last_checked, "isoformat") else None,
                }
            )
        return json.dumps(result)

    @mcp.tool()
    async def list_templates() -> str:
        """List all available label templates.

        Returns a JSON array of template summaries with name, description, dimensions,
        supported printers, and field definitions.
        """
        templates = _app_state.get("templates", {})
        result = []
        for t in templates.values():
            result.append(
                {
                    "name": t.name,
                    "description": t.description,
                    "width_mm": t.dimensions.width_mm,
                    "height_mm": t.dimensions.height_mm,
                    "supported_printers": t.supported_printers,
                    "fields": [f.model_dump(mode="json") for f in t.fields],
                }
            )
        return json.dumps(result)

    @mcp.tool()
    async def get_template(name: str) -> str:
        """Get the full configuration of a template by name.

        Args:
            name: Template name to look up.

        Returns the full template config as JSON; fails if the template does not exist.
        """
        templates = _app_state.get("templates", {})
        if name not in templates:
            raise ToolError(f"Template '{name}' not found")
        template = templates[name]
        return json.dumps(template.model_dump(exclude_none=True, mode="json"))

    @mcp.tool()
    async def preview_label(
        template_name: str,
        data: dict[str, Any],
        printer: str | None = None,
    ) -> list[Image | str]:
        """Render a label without printing it.

        Nothing is sent to a printer. For image templates this returns a PNG image of
        the label; for text (Jinja ZPL/EPL2) templates it returns the rendered printer
        commands as text. Use this to check a label before print_label.

        Args:
            template_name: Name of the template to use.
            data: Dictionary of field values for the template.
            printer: Printer name (optional; checked against the template if given).
        """
        templates = _app_state.get("templates", {})
        if template_name not in templates:
            raise ToolError(f"Template '{template_name}' not found")
        template = templates[template_name]
        try:
            if printer:
                select_printer(template, _app_state.get("printers", {}), printer)
            rendered = render_preview(template, data, _app_state.get("jinja_engine"), _app_state.get("image_engine"))
        except PrintError as e:
            raise ToolError(e.message) from e
        except Exception as e:
            raise ToolError(f"Template rendering failed: {e}") from e

        if isinstance(rendered, bytes):
            return [Image(data=rendered, format="png"), f"Preview of '{template_name}' (not printed)"]
        return [rendered]

    @mcp.tool()
    async def print_label(
        template_name: str,
        data: dict[str, Any],
        printer: str | None = None,
        quantity: int = 1,
    ) -> str:
        """Print a label using a template. This produces a physical label.

        Check it with preview_label first. If the printer is offline the job is only
        queued (queued is true, printer_online false) and prints when the printer
        returns; use get_job_status to follow it.

        Args:
            template_name: Name of the template to use.
            data: Dictionary of field values for the template.
            printer: Printer name to use (optional, auto-selects if not specified).
            quantity: Number of copies to print (default 1).

        Returns a JSON object with job_id, status, printer, printer_online, queued and message.
        """
        try:
            outcome = await submit_print(
                template_name,
                data,
                printer,
                quantity,
                templates=_app_state.get("templates", {}),
                printers=_app_state.get("printers", {}),
                queue=_app_state.get("queue"),
                jinja_engine=_app_state.get("jinja_engine"),
                image_engine=_app_state.get("image_engine"),
            )
        except PrintError as e:
            raise ToolError(e.message) from e

        if outcome.printer_online:
            message = "Label submitted for printing"
        else:
            message = f"Label queued - printer '{outcome.printer_name}' is offline"
        return json.dumps(
            {
                "job_id": str(outcome.job.id),
                "status": outcome.job.status.value,
                "printer": outcome.printer_name,
                "printer_online": outcome.printer_online,
                "queued": not outcome.printer_online,
                "message": message,
            }
        )

    @mcp.tool()
    async def get_job_status(job_id: str) -> str:
        """Get the status of a print job.

        Args:
            job_id: The job_id returned by print_label.

        Returns a JSON object with job_id, status (pending, printing, completed, failed
        or expired) and message. Jobs are held in memory only and are lost on restart.
        """
        queue = _app_state.get("queue")
        if queue is None:
            raise ToolError("Print queue not initialized")
        job = queue.get_job(job_id)
        if not job:
            raise ToolError(f"Job '{job_id}' not found")
        return json.dumps(
            {
                "job_id": job_id,
                "status": job.status.value,
                "message": job.error_message or f"Job status: {job.status}",
            }
        )

    if allow_template_writes:

        @mcp.tool()
        async def create_template(template_json: str) -> str:
            """Create a new label template.

            Args:
                template_json: JSON string of the template configuration. Must include at minimum
                    'name' and 'dimensions' (with width_mm/height_mm). See get_template for
                    the full schema.

            Returns a JSON object with name, status ("created"), and message.
            """
            templates = _app_state.get("templates", {})
            templates_path = _app_state.get("templates_path")
            if templates_path is None:
                raise ToolError("Templates path not configured")
            template = _parse_template(template_json)
            try:
                create_template_on_disk(template, templates_path, templates, **_font_settings())
            except TemplateCRUDError as e:
                raise ToolError(e.message) from e
            return json.dumps(
                {
                    "name": template.name,
                    "status": "created",
                    "message": f"Template '{template.name}' created",
                }
            )

        @mcp.tool()
        async def update_template(name: str, template_json: str) -> str:
            """Update an existing label template.

            Args:
                name: Name of the template to update (must already exist).
                template_json: JSON string of the updated template configuration.

            Returns a JSON object with name, status ("updated"), and message.
            """
            templates = _app_state.get("templates", {})
            templates_path = _app_state.get("templates_path")
            if templates_path is None:
                raise ToolError("Templates path not configured")
            template = _parse_template(template_json)
            try:
                update_template_on_disk(name, template, templates_path, templates, **_font_settings())
            except TemplateCRUDError as e:
                raise ToolError(e.message) from e
            return json.dumps(
                {
                    "name": template.name,
                    "status": "updated",
                    "message": f"Template '{name}' updated",
                }
            )

    return mcp
