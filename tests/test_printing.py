"""Tests for the print path shared by REST, MCP, the web UI and the Cloudflare consumer."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from labelable.models.template import LabelDimensions, TemplateConfig, TemplateField
from labelable.printing import PrintError, render_preview, select_printer, submit_print


def _template(supported=("a", "b")):
    return TemplateConfig(
        name="t",
        dimensions=LabelDimensions(width_mm=40, height_mm=28),
        supported_printers=list(supported),
        fields=[TemplateField(name="title", type="string", required=True)],
        template="^XA^FD{{ title }}^FS^XZ",
    )


def _printer(online=True):
    printer = MagicMock()
    printer.online_status = AsyncMock(return_value=online)
    return printer


class TestSelectPrinter:
    def test_first_compatible(self):
        assert select_printer(_template(), {"x": 1, "b": 2, "a": 3}, None) == "b"

    def test_requested_wins(self):
        assert select_printer(_template(), {"a": 1, "b": 2}, "b") == "b"

    @pytest.mark.parametrize(
        ("printers", "requested", "status"),
        [({"x": 1}, None, 400), ({"a": 1}, "zzz", 404), ({"a": 1, "x": 2}, "x", 400)],
    )
    def test_errors_carry_http_status(self, printers, requested, status):
        with pytest.raises(PrintError) as exc:
            select_printer(_template(), printers, requested)
        assert exc.value.status_code == status


class TestSubmitPrint:
    async def _submit(self, **overrides):
        jinja = MagicMock()
        jinja.render = MagicMock(return_value=b"^XA^XZ")
        queue = MagicMock()
        queue.submit = AsyncMock()
        args = {
            "templates": {"t": _template()},
            "printers": {"a": _printer()},
            "queue": queue,
            "jinja_engine": jinja,
            "image_engine": None,
        }
        args.update(overrides)
        outcome = await submit_print("t", {"title": "x"}, None, 1, **args)
        return outcome, args

    async def test_submits_and_reports_online(self):
        outcome, args = await self._submit()
        assert outcome.printer_online is True
        assert outcome.printer_name == "a"
        args["queue"].submit.assert_awaited_once_with(outcome.job)
        assert outcome.job.rendered_content == b"^XA^XZ"

    async def test_offline_printer_still_queues(self):
        outcome, args = await self._submit(printers={"a": _printer(online=False)})
        assert outcome.printer_online is False
        args["queue"].submit.assert_awaited_once()

    async def test_quantity_is_in_render_context(self):
        _, args = await self._submit()
        assert args["jinja_engine"].render.call_args.args[1] == {"title": "x", "quantity": 1}

    async def test_missing_template_is_404(self):
        with pytest.raises(PrintError) as exc:
            await self._submit(templates={})
        assert exc.value.status_code == 404

    async def test_uninitialised_queue_is_500(self):
        with pytest.raises(PrintError) as exc:
            await self._submit(queue=None)
        assert exc.value.status_code == 500

    async def test_render_failure_is_400_and_not_queued(self):
        jinja = MagicMock()
        jinja.render = MagicMock(side_effect=RuntimeError("boom"))
        queue = MagicMock()
        queue.submit = AsyncMock()
        with pytest.raises(PrintError, match="Template rendering failed: boom") as exc:
            await self._submit(jinja_engine=jinja, queue=queue)
        assert exc.value.status_code == 400
        queue.submit.assert_not_awaited()


def test_render_preview_text_for_jinja():
    jinja = MagicMock()
    jinja.render = MagicMock(return_value=b"^XA^FDhi^FS^XZ")
    assert render_preview(_template(), {"title": "hi"}, jinja, None) == "^XA^FDhi^FS^XZ"
