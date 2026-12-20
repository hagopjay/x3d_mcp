"""src/mcp_compat.py: one interface on MCP SDK 1.x and 2.x (CI runs the suite on both)."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from x3d_mcp import mcp_compat  # noqa: E402
from x3d_mcp.mcp_compat import FastMCP, call_tool, input_schema, output_schema, tool_content  # noqa: E402


def test_major_matches_the_installed_sdk():
    from importlib.metadata import version
    assert mcp_compat.MCP_MAJOR == int(version("mcp").split(".")[0])


def test_http_options_live_on_settings_as_in_1x():
    m = FastMCP("x", host="0.0.0.0", port=8123)
    assert (m.settings.host, m.settings.port, m.settings.streamable_http_path) == ("0.0.0.0", 8123, "/mcp")
    assert m.settings.transport_security is None          # a public bind turns nothing on by itself


def test_a_loopback_bind_turns_on_the_host_checks():
    ts = FastMCP("x", host="127.0.0.1").settings.transport_security
    assert ts is not None and ts.enable_dns_rebinding_protection and "127.0.0.1:*" in ts.allowed_hosts


def test_call_tool_gives_content_blocks_and_schemas_read_on_both_majors():
    m = FastMCP("x")

    @m.tool(structured_output=False)
    def echo(text: str) -> str:
        return text.upper()

    blocks = asyncio.run(call_tool(m, "echo", {"text": "box"}))
    assert [b.text for b in blocks] == ["BOX"]
    tool = next(t for t in asyncio.run(m.list_tools()) if t.name == "echo")
    assert list(input_schema(tool)["properties"]) == ["text"] and output_schema(tool) is None


def test_tool_content_accepts_every_result_shape():
    class Block:
        text = "a"

    class Result:
        content = [Block()]

    assert tool_content([Block()])[0].text == "a"            # 1.x unstructured
    assert tool_content(([Block()], {"result": "a"}))[0].text == "a"   # 1.x structured
    assert tool_content(Result())[0].text == "a"             # 2.x CallToolResult
