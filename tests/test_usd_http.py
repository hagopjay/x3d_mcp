"""The USD tools over a real HTTP server: X3D in, a zip of the asset out as a blob, and that blob back in."""
import asyncio
import io
import json
import threading
import time
import zipfile

import httpx
import pytest

pytest.importorskip("numpy")
pytest.importorskip("pxr", reason="usd extra not installed")

import uvicorn  # noqa: E402

from x3d_mcp.mcp_compat import FastMCP, http_session  # noqa: E402
from x3d_mcp.tools import transfer as blob_tools  # noqa: E402
from x3d_mcp.tools import usd_simready  # noqa: E402
from x3d_mcp.transfer import blobs, routes  # noqa: E402
from x3d_mcp.transfer.blobs import BlobConfig  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore:Use `streamable_http_client` instead:DeprecationWarning")
TOKEN = "t" * 8 + "k" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}
BOX = '<X3D profile="Interchange" version="4.0"><Scene><Transform DEF="Crate"><Shape><Appearance><Material/></Appearance><Box size="1 1 1"/></Shape></Transform></Scene></X3D>'


@pytest.fixture
def url(monkeypatch):
    monkeypatch.delenv("MCP_TRANSPORT", raising=False)
    blobs.reset()
    cfg = BlobConfig(enabled=True, http=True, token=TOKEN, max_bytes=64 << 20, mem_bytes=32 << 20, quota_bytes=200 << 20)
    blobs.configure(cfg)
    mcp = FastMCP("usd-http-test")
    usd_simready.register(mcp)
    blob_tools.register(mcp)
    routes.register(mcp, cfg)
    server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(.025)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=10)
    blobs.reset()


def call(url, headers, tool, **args):
    async def go():
        async with http_session(url + "/mcp", headers) as s:
            return (await s.call_tool(tool, args)).content[0].text
    return json.loads(asyncio.run(go()))


def test_an_asset_goes_out_and_comes_back_as_a_blob(url):
    r = call(url, AUTH, "x3d_to_usd", content=BOX, name="crate", mass=12, check=False, trial=False)
    assert r["read_back"]["agrees"] and r["usd"] == "crate/crate.usd" and "folder" not in r
    data = httpx.get(f"{url}/blob/{r['blob_id']}", headers=AUTH).content
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "crate/crate.usd" in names and "crate-stage.usda" in names
    back = call(url, AUTH, "usd_to_x3d", blob_id=r["blob_id"])
    assert back["read_back"]["agrees"] and "Crate" in back["document"] and 'mass="12"' in back["document"]


def test_the_rules_of_the_transport_hold(url, tmp_path):
    f = tmp_path / "a.x3d"
    f.write_text(BOX)
    assert "bearer" in call(url, None, "x3d_to_usd", content=BOX, check=False, trial=False)["error"].lower()
    assert "HTTP" in call(url, AUTH, "x3d_to_usd", path=str(f))["error"]
    assert "stdio" in call(url, AUTH, "x3d_to_usd", content=BOX, out_dir=str(tmp_path / "o"))["error"]
    assert "stdio" in call(url, AUTH, "usd_to_x3d", path=str(f))["error"]
    assert "stdio" in call(url, AUTH, "simready_annotate_x3d", content=BOX, author="A", out_path=str(tmp_path / "w.x3d"))["error"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.x3d"]
