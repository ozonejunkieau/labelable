"""The print path shared by the REST API, MCP, the web UI and the Cloudflare consumer.

Printer selection, rendering and job submission live here once, so the entry
points cannot drift apart. Entry points translate ``PrintError`` into their own
error type (HTTP status, MCP tool error, queue retry/discard).
"""

import logging
from dataclasses import dataclass
from typing import Any

from labelable.models.job import PrintJob, resolve_quantity
from labelable.models.template import EngineType, TemplateConfig
from labelable.printers import dpi_mismatch_warning

logger = logging.getLogger(__name__)


class PrintError(Exception):
    """A print request that cannot be carried out.

    ``status_code`` is the HTTP status the REST API reports for it.
    """

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class PrintOutcome:
    """A submitted job, and whether the printer was online when it was queued."""

    job: PrintJob
    printer_name: str
    printer_online: bool


def select_printer(template: TemplateConfig, printers: dict, requested: str | None) -> str:
    """Pick the printer for a template: the requested one, else the first compatible."""
    printer_name = requested
    if not printer_name:
        for name in printers:
            if name in template.supported_printers:
                printer_name = name
                break
    if not printer_name:
        raise PrintError("No printer specified and no compatible printer found", 400)
    if printer_name not in printers:
        raise PrintError(f"Printer '{printer_name}' not found", 404)
    if printer_name not in template.supported_printers:
        raise PrintError(f"Printer '{printer_name}' not in template's supported_printers list", 400)
    return printer_name


def render_label(
    template: TemplateConfig,
    context: dict[str, Any],
    printer: Any,
    jinja_engine: Any,
    image_engine: Any,
) -> bytes:
    """Render a template into the bytes the printer's transport expects."""
    if template.engine == EngineType.IMAGE:
        if not image_engine:
            raise PrintError("Image engine not initialized", 500)
        # "zpl", "epl2", "ptouch" or "ptouch_raw", decided by the transport
        rendered = image_engine.render(template, context, output_format=printer.output_format)
        if dpi_warning := dpi_mismatch_warning(printer, template):
            logger.warning(dpi_warning)
        return rendered
    return jinja_engine.render(template, context)


async def submit_print(
    template_name: str,
    data: dict[str, Any],
    requested_printer: str | None,
    requested_quantity: object,
    *,
    templates: dict,
    printers: dict,
    queue: Any,
    jinja_engine: Any,
    image_engine: Any,
) -> PrintOutcome:
    """Validate, render and queue a print job (the REST and MCP path)."""
    if queue is None:
        raise PrintError("Print queue not initialized", 500)
    if jinja_engine is None:
        raise PrintError("Template engine not initialized", 500)
    if template_name not in templates:
        raise PrintError(f"Template '{template_name}' not found", 404)

    template = templates[template_name]
    printer_name = select_printer(template, printers, requested_printer)
    printer = printers[printer_name]

    # A template's fixed quantity wins over the request
    try:
        quantity = resolve_quantity(requested_quantity, template.quantity)
    except ValueError as e:
        raise PrintError(str(e), 400) from e

    # quantity is in the context for templates that print "1 of {{ quantity }}"
    context = {**data, "quantity": quantity}
    try:
        rendered = render_label(template, context, printer, jinja_engine, image_engine)
    except PrintError:
        raise
    except Exception as e:
        raise PrintError(f"Template rendering failed: {e}", 400) from e

    job = PrintJob(
        template_name=template_name,
        printer_name=printer_name,
        data=data,
        quantity=quantity,
        rendered_content=rendered,
    )

    # Read before submitting: this is what decides between "printing" and "queued"
    online = await printer.online_status()
    await queue.submit(job)
    return PrintOutcome(job=job, printer_name=printer_name, printer_online=online)


def render_preview(template: TemplateConfig, data: dict[str, Any], jinja_engine: Any, image_engine: Any) -> bytes | str:
    """Render without printing: PNG bytes for image templates, text for the rest."""
    context = {**data, "quantity": resolve_quantity(None, template.quantity)}
    if template.engine == EngineType.IMAGE:
        if not image_engine:
            raise PrintError("Image engine not initialized", 500)
        return image_engine.render_preview(template, context)
    if jinja_engine is None:
        raise PrintError("Template engine not initialized", 500)
    return jinja_engine.render(template, context).decode("utf-8", errors="replace")
