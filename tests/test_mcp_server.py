"""Tests for MCP server tools."""

import base64
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

mcp_mod = pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from labelable.api.mcp_server import create_mcp_server, set_app_state  # noqa: E402
from labelable.models.job import JobStatus, PrintJob  # noqa: E402
from labelable.models.template import EngineType, LabelDimensions, TemplateConfig, TemplateField  # noqa: E402


def _make_template(name: str = "test-label") -> TemplateConfig:
    return TemplateConfig(
        name=name,
        description="A test template",
        dimensions=LabelDimensions(width_mm=40, height_mm=28),
        supported_printers=["zpl"],
        fields=[TemplateField(name="title", type="string", required=True)],
    )


def _mock_printer(name: str = "zpl", printer_type: str = "zpl", online: bool = True):
    printer = AsyncMock()
    printer.name = name
    printer.config = MagicMock()
    printer.config.type = MagicMock()
    printer.config.type.value = printer_type
    printer.is_online = AsyncMock(return_value=online)
    # Request paths use the cache-first online_status(); follow is_online
    printer.online_status = lambda: printer.is_online()
    printer.last_checked = None
    return printer


@pytest.fixture
def setup_state(tmp_path: Path):
    """Set up MCP app state with mock printers and templates."""
    template = _make_template()
    templates = {"test-label": template}
    printer = _mock_printer()
    printers = {"zpl": printer}
    queue = MagicMock()
    queue.get_queue_size = MagicMock(return_value=0)
    queue.submit = AsyncMock()
    jinja_engine = MagicMock()
    jinja_engine.render = MagicMock(return_value=b"^XA^FDTest^FS^XZ")

    set_app_state(
        printers=printers,
        templates=templates,
        queue=queue,
        jinja_engine=jinja_engine,
        templates_path=tmp_path,
    )

    return {
        "printers": printers,
        "templates": templates,
        "queue": queue,
        "jinja_engine": jinja_engine,
        "tmp_path": tmp_path,
    }


@pytest.fixture
def mcp_server(setup_state):
    """Create an MCP server instance with the template write tools enabled."""
    return create_mcp_server(allow_template_writes=True)


class TestListPrinters:
    async def test_returns_printer_list(self, mcp_server, setup_state):
        # Call the tool function directly via the server's tool registry
        result = await _call_tool(mcp_server, "list_printers", {})
        data = json.loads(result)
        assert len(data) == 1
        assert data[0]["name"] == "zpl"
        assert data[0]["online"] is True
        assert data[0]["queue_size"] == 0


class TestListTemplates:
    async def test_returns_template_list(self, mcp_server, setup_state):
        result = await _call_tool(mcp_server, "list_templates", {})
        data = json.loads(result)
        assert len(data) == 1
        assert data[0]["name"] == "test-label"
        assert len(data[0]["fields"]) == 1


class TestGetTemplate:
    async def test_returns_template(self, mcp_server, setup_state):
        result = await _call_tool(mcp_server, "get_template", {"name": "test-label"})
        data = json.loads(result)
        assert data["name"] == "test-label"
        assert data["description"] == "A test template"

    async def test_not_found(self, mcp_server, setup_state):
        result = await _call_tool(mcp_server, "get_template", {"name": "nonexistent"})
        data = json.loads(result)
        assert "error" in data


class TestPrintLabel:
    async def test_print_success(self, mcp_server, setup_state):
        result = await _call_tool(
            mcp_server,
            "print_label",
            {
                "template_name": "test-label",
                "data": {"title": "Hello"},
                "printer": "zpl",
            },
        )
        data = json.loads(result)
        assert "job_id" in data
        assert data["message"] == "Label submitted for printing"
        setup_state["queue"].submit.assert_called_once()

    @pytest.mark.parametrize("quantity", [0, -1, 101])
    async def test_quantity_out_of_range_rejected(self, mcp_server, setup_state, quantity):
        result = await _call_tool(
            mcp_server,
            "print_label",
            {"template_name": "test-label", "data": {"title": "x"}, "printer": "zpl", "quantity": quantity},
        )
        assert "error" in json.loads(result)
        setup_state["queue"].submit.assert_not_called()

    async def test_fixed_template_quantity_wins(self, mcp_server, setup_state):
        setup_state["templates"]["test-label"].quantity = 2
        await _call_tool(
            mcp_server,
            "print_label",
            {"template_name": "test-label", "data": {"title": "x"}, "printer": "zpl", "quantity": 7},
        )
        assert setup_state["queue"].submit.call_args.args[0].quantity == 2

    async def test_template_not_found(self, mcp_server, setup_state):
        result = await _call_tool(
            mcp_server,
            "print_label",
            {
                "template_name": "nonexistent",
                "data": {},
            },
        )
        data = json.loads(result)
        assert "error" in data

    async def test_printer_not_found(self, mcp_server, setup_state):
        result = await _call_tool(
            mcp_server,
            "print_label",
            {
                "template_name": "test-label",
                "data": {"title": "Hello"},
                "printer": "nonexistent",
            },
        )
        data = json.loads(result)
        assert "error" in data


class TestCreateTemplate:
    async def test_create_success(self, mcp_server, setup_state):
        template_data = {
            "name": "new-label",
            "description": "Brand new",
            "dimensions": {"width_mm": 50, "height_mm": 30},
            "supported_printers": ["zpl"],
        }
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": json.dumps(template_data),
            },
        )
        data = json.loads(result)
        assert data["status"] == "created"
        assert data["name"] == "new-label"

        # Verify in templates dict
        assert "new-label" in setup_state["templates"]

        # Verify file on disk
        assert (setup_state["tmp_path"] / "new-label.yaml").exists()

    async def test_create_duplicate(self, mcp_server, setup_state):
        template_data = {
            "name": "test-label",
            "dimensions": {"width_mm": 40, "height_mm": 28},
        }
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": json.dumps(template_data),
            },
        )
        data = json.loads(result)
        assert "error" in data
        assert "already exists" in data["error"]

    async def test_create_invalid_json_no_file_written(self, mcp_server, setup_state):
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": "not json",
            },
        )
        data = json.loads(result)
        assert "error" in data

        # No file should be written
        assert list(setup_state["tmp_path"].iterdir()) == []

    async def test_create_invalid_schema_no_file_written(self, mcp_server, setup_state):
        """Valid JSON but missing required fields should not write to disk."""
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": json.dumps({"not_a_template": True}),
            },
        )
        data = json.loads(result)
        assert "error" in data
        assert "Invalid template schema" in data["error"]

        assert list(setup_state["tmp_path"].iterdir()) == []

    async def test_create_path_traversal_no_file_written(self, mcp_server, setup_state):
        """Path traversal names should be rejected before writing."""
        template_data = {
            "name": "../evil",
            "dimensions": {"width_mm": 40, "height_mm": 28},
        }
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": json.dumps(template_data),
            },
        )
        data = json.loads(result)
        assert "error" in data

        assert list(setup_state["tmp_path"].iterdir()) == []

    async def test_create_duplicate_no_extra_file(self, mcp_server, setup_state):
        """Duplicate create should not write a second file."""
        template_data = {
            "name": "test-label",
            "dimensions": {"width_mm": 40, "height_mm": 28},
        }
        result = await _call_tool(
            mcp_server,
            "create_template",
            {
                "template_json": json.dumps(template_data),
            },
        )
        data = json.loads(result)
        assert "error" in data

        # No file should exist (the original was only in-memory, not on disk)
        assert list(setup_state["tmp_path"].iterdir()) == []


class TestUpdateTemplate:
    async def test_update_success(self, mcp_server, setup_state):
        updated = {
            "name": "test-label",
            "description": "Updated",
            "dimensions": {"width_mm": 40, "height_mm": 28},
            "supported_printers": ["zpl"],
        }
        result = await _call_tool(
            mcp_server,
            "update_template",
            {
                "name": "test-label",
                "template_json": json.dumps(updated),
            },
        )
        data = json.loads(result)
        assert data["status"] == "updated"
        assert setup_state["templates"]["test-label"].description == "Updated"

    async def test_update_not_found(self, mcp_server, setup_state):
        updated = {
            "name": "nonexistent",
            "dimensions": {"width_mm": 40, "height_mm": 28},
        }
        result = await _call_tool(
            mcp_server,
            "update_template",
            {
                "name": "nonexistent",
                "template_json": json.dumps(updated),
            },
        )
        data = json.loads(result)
        assert "error" in data
        assert "not found" in data["error"]


async def _call_tool(mcp_server, tool_name: str, arguments: dict) -> str:
    """Call an MCP tool directly and return the text result.

    A tool failure (``ToolError``, reported to clients as ``isError: true``) is
    returned as ``{"error": message}`` JSON so the failure cases below can
    assert on the message; TestToolErrors checks the error behaviour itself.
    """
    try:
        result = await mcp_server.call_tool(tool_name, arguments)
    except ToolError as e:
        return json.dumps({"error": str(e)})
    # MCPServer.call_tool returns a CallToolResult; mcp 1.x returned a
    # (content_list, metadata) tuple.
    content_list = result.content
    assert len(content_list) > 0
    return content_list[0].text


class TestToolErrors:
    """Failures are MCP errors (isError true), not JSON text in a success result."""

    async def test_failure_raises_tool_error(self, mcp_server, setup_state):
        with pytest.raises(ToolError, match="not found"):
            await mcp_server.call_tool("get_template", {"name": "nonexistent"})

    async def test_print_failure_raises_tool_error(self, mcp_server, setup_state):
        with pytest.raises(ToolError, match="not found"):
            await mcp_server.call_tool("print_label", {"template_name": "nope", "data": {}})
        setup_state["queue"].submit.assert_not_called()

    async def test_render_failure_raises_tool_error(self, mcp_server, setup_state):
        setup_state["jinja_engine"].render.side_effect = RuntimeError("boom")
        with pytest.raises(ToolError, match="Template rendering failed: boom"):
            await mcp_server.call_tool("print_label", {"template_name": "test-label", "data": {}, "printer": "zpl"})


class TestPrintLabelOffline:
    async def test_online_printer_not_reported_queued(self, mcp_server, setup_state):
        data = json.loads(
            await _call_tool(mcp_server, "print_label", {"template_name": "test-label", "data": {"title": "x"}})
        )
        assert data["printer_online"] is True
        assert data["queued"] is False
        assert data["printer"] == "zpl"
        assert data["message"] == "Label submitted for printing"

    async def test_offline_printer_reports_queued(self, mcp_server, setup_state):
        setup_state["printers"]["zpl"].is_online.return_value = False
        data = json.loads(
            await _call_tool(mcp_server, "print_label", {"template_name": "test-label", "data": {"title": "x"}})
        )
        assert data["printer_online"] is False
        assert data["queued"] is True
        assert data["message"] == "Label queued - printer 'zpl' is offline"
        # Still submitted, so it prints when the printer returns
        setup_state["queue"].submit.assert_called_once()

    async def test_unsupported_printer_rejected(self, mcp_server, setup_state):
        setup_state["printers"]["other"] = _mock_printer("other")
        result = json.loads(
            await _call_tool(mcp_server, "print_label", {"template_name": "test-label", "data": {}, "printer": "other"})
        )
        assert "supported_printers" in result["error"]


class TestGetJobStatus:
    async def test_returns_status(self, mcp_server, setup_state):
        job = PrintJob(template_name="test-label", printer_name="zpl", data={}, status=JobStatus.COMPLETED)
        setup_state["queue"].get_job = MagicMock(return_value=job)
        data = json.loads(await _call_tool(mcp_server, "get_job_status", {"job_id": str(job.id)}))
        assert data == {"job_id": str(job.id), "status": "completed", "message": "Job status: completed"}

    async def test_failed_job_reports_error_message(self, mcp_server, setup_state):
        job = PrintJob(
            template_name="t", printer_name="zpl", data={}, status=JobStatus.FAILED, error_message="paper out"
        )
        setup_state["queue"].get_job = MagicMock(return_value=job)
        data = json.loads(await _call_tool(mcp_server, "get_job_status", {"job_id": str(job.id)}))
        assert data["status"] == "failed"
        assert data["message"] == "paper out"

    async def test_unknown_job_is_an_error(self, mcp_server, setup_state):
        setup_state["queue"].get_job = MagicMock(return_value=None)
        with pytest.raises(ToolError, match="not found"):
            await mcp_server.call_tool("get_job_status", {"job_id": "nope"})


class TestPreviewLabel:
    async def test_jinja_template_returns_rendered_text(self, mcp_server, setup_state):
        result = await mcp_server.call_tool("preview_label", {"template_name": "test-label", "data": {"title": "x"}})
        assert [c.type for c in result.content] == ["text"]
        assert result.content[0].text == "^XA^FDTest^FS^XZ"
        # Nothing printed or queued
        setup_state["queue"].submit.assert_not_called()

    async def test_image_template_returns_png(self, mcp_server, setup_state):
        template = _make_template("img")
        template.engine = EngineType.IMAGE
        setup_state["templates"]["img"] = template
        png = b"\x89PNG\r\n\x1a\nfake"
        image_engine = MagicMock()
        image_engine.render_preview = MagicMock(return_value=png)
        set_app_state(
            setup_state["printers"],
            setup_state["templates"],
            setup_state["queue"],
            setup_state["jinja_engine"],
            image_engine,
            templates_path=setup_state["tmp_path"],
        )
        result = await mcp_server.call_tool("preview_label", {"template_name": "img", "data": {"title": "x"}})
        image = result.content[0]
        assert image.type == "image"
        assert image.mime_type == "image/png"
        assert base64.b64decode(image.data) == png
        setup_state["queue"].submit.assert_not_called()

    async def test_real_image_engine_renders_a_png(self, setup_state):
        from labelable.models.template import BoundingBox, TextElement
        from labelable.templates.image_engine import ImageTemplateEngine

        template = TemplateConfig(
            name="real",
            dimensions=LabelDimensions(width_mm=40, height_mm=20),
            supported_printers=["zpl"],
            engine=EngineType.IMAGE,
            fields=[TemplateField(name="title", type="string", required=True)],
            elements=[
                TextElement(
                    type="text",
                    field="title",
                    bounds=BoundingBox(x_mm=2, y_mm=2, width_mm=36, height_mm=10),
                    font_size=12,
                )
            ],
        )
        setup_state["templates"]["real"] = template
        set_app_state(
            setup_state["printers"],
            setup_state["templates"],
            setup_state["queue"],
            setup_state["jinja_engine"],
            ImageTemplateEngine(),
        )
        result = await create_mcp_server().call_tool(
            "preview_label", {"template_name": "real", "data": {"title": "Hi"}}
        )
        image = result.content[0]
        assert image.type == "image"
        assert base64.b64decode(image.data).startswith(b"\x89PNG")

    async def test_unknown_template_is_an_error(self, mcp_server, setup_state):
        with pytest.raises(ToolError, match="not found"):
            await mcp_server.call_tool("preview_label", {"template_name": "nope", "data": {}})

    async def test_bad_printer_is_an_error(self, mcp_server, setup_state):
        with pytest.raises(ToolError, match="Printer 'nope' not found"):
            await mcp_server.call_tool("preview_label", {"template_name": "test-label", "data": {}, "printer": "nope"})

    async def test_render_failure_is_an_error(self, mcp_server, setup_state):
        setup_state["jinja_engine"].render.side_effect = RuntimeError("missing field")
        with pytest.raises(ToolError, match="Template rendering failed: missing field"):
            await mcp_server.call_tool("preview_label", {"template_name": "test-label", "data": {}})


class TestTemplateWritesGate:
    async def test_write_tools_absent_by_default(self, setup_state):
        names = {t.name for t in await create_mcp_server().list_tools()}
        assert {"list_printers", "list_templates", "get_template", "print_label", "preview_label"} <= names
        assert "get_job_status" in names
        assert "create_template" not in names
        assert "update_template" not in names

    async def test_write_tools_present_when_enabled(self, setup_state):
        names = {t.name for t in await create_mcp_server(allow_template_writes=True).list_tools()}
        assert {"create_template", "update_template"} <= names

    async def test_disabled_create_cannot_be_called(self, setup_state):
        with pytest.raises(ToolError):
            await create_mcp_server().call_tool("create_template", {"template_json": "{}"})
        assert list(setup_state["tmp_path"].iterdir()) == []
