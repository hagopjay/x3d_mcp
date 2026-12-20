"""Tests for the X3DOM rendering tool.

Mirrors the 7 X3DOM tests in
https://github.com/niknarra/x3d-mcp/blob/main/tests/test_generation.py
(Nikhil Narra, Nicholas Polys -- Virginia Tech / Web3D Consortium).
"""

import pytest


from x3d_mcp.tools.render import _x3dom_page, _x3dom_starter


def test_basic_page():
    html = _x3dom_page("<shape><box></box></shape>", title="Test")
    assert "x3dom.js" in html
    assert "x3dom.css" in html
    assert "<x3d" in html
    assert "<scene>" in html
    assert "box" in html
    assert "<title>Test</title>" in html


def test_from_full_x3d_document():
    from x3d.x3d import X3D, Scene, Viewpoint, Shape, Box

    model = X3D(
        profile="Interchange", version="4.1",
        Scene=Scene(children=[
            Viewpoint(description="Source View", position=(0, 0, 10)),
            Shape(geometry=Box()),
        ]),
    )
    x3d_xml = model.XML()

    html = _x3dom_page(x3d_xml, title="Converted")
    assert "x3dom.js" in html
    assert "viewpoint" in html.lower()
    assert "<title>Converted</title>" in html


def test_custom_dimensions():
    html = _x3dom_page("<box></box>", width="100%", height="100vh")
    assert "100%" in html
    assert "100vh" in html


def test_default_dimensions_are_hd():
    from x3d_mcp.tools.render import _DEFAULT_WIDTH, _DEFAULT_HEIGHT
    assert (_DEFAULT_WIDTH, _DEFAULT_HEIGHT) == (1280, 720)
    assert _DEFAULT_WIDTH * 9 == _DEFAULT_HEIGHT * 16
    for html in (_x3dom_page("<box></box>"), _x3dom_starter()):
        assert 'width="1280px" height="720px"' in html


def test_show_stats():
    html = _x3dom_page("<box></box>", show_stats=True)
    assert 'showStat="true"' in html


def test_show_log():
    html = _x3dom_page("<box></box>", show_log=True)
    assert 'showLog="true"' in html


def test_html_escaping_in_title():
    html = _x3dom_page("<box></box>", title='<script>alert("xss")</script>')
    title_inner = html.split("<title>")[1].split("</title>")[0]
    assert "<script>" not in title_inner


def test_starter_generates_complete_page():
    html = _x3dom_starter("Starter")
    assert "<!DOCTYPE html>" in html
    assert "x3dom.js" in html
    assert "<scene>" in html
    assert "box" in html
    assert "material" in html
    assert "directionallight" in html.lower()


# ---- helpers that don't need a browser ----

def test_ensure_full_x3d_wraps_fragment():
    from x3d_mcp.tools.render import _ensure_full_x3d
    out = _ensure_full_x3d('<Shape><Box/></Shape>')
    assert out.lstrip().startswith("<?xml")
    assert "<X3D" in out and "<Scene>" in out and "<Box/>" in out
    # a full document is passed through untouched
    full = '<?xml version="1.0"?>\n<X3D profile="Immersive"><Scene/></X3D>'
    assert _ensure_full_x3d(full) == full


def test_xite_page_loads_scene():
    from x3d_mcp.tools.render import _xite_page
    html = _xite_page(320, 240)
    assert "x_ite" in html
    assert 'src="scene.x3d"' in html


# ---- render_image: actual headless X_ITE render (Playwright-gated) ----

def test_render_xite_smoke():
    pytest.importorskip("playwright")
    import asyncio
    from x3d_mcp.tools.render import _render_xite_async
    scene = (
        '<X3D profile="Immersive" version="4.1"><Scene>'
        '<Viewpoint position="0 0 6"/>'
        '<DirectionalLight direction="-0.3 -0.5 -1" intensity="1"/>'
        '<Shape><Appearance><Material diffuseColor="0.85 0.2 0.2"/></Appearance>'
        '<Box size="2 2 2"/></Shape></Scene></X3D>'
    )
    png = asyncio.run(_render_xite_async(scene, 320, 240, 6000))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"   # valid PNG signature
    assert len(png) > 500                     # not an empty frame


def test_render_xite_path_smoke(tmp_path):
    pytest.importorskip("playwright")
    import asyncio
    from x3d_mcp.tools.render import _render_xite_path_async
    f = tmp_path / "scene.x3d"
    f.write_text(
        '<X3D profile="Immersive" version="4.1"><Scene>'
        '<Viewpoint position="0 0 6"/>'
        '<DirectionalLight direction="-0.3 -0.5 -1" intensity="1"/>'
        '<Shape><Appearance><Material diffuseColor="0.2 0.6 0.9"/></Appearance>'
        '<Box size="2 2 2"/></Shape></Scene></X3D>'
    )
    png = asyncio.run(_render_xite_path_async(str(f), 320, 240, 6000))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 500
    # the temp preview page is cleaned up
    assert not list(tmp_path.glob("._x3d_render_*.html"))


# ---- blank / near-empty frame detection (no browser needed) ----

def _png(size, fill, rect=None, rect_fill=(200, 40, 40)):
    PIL = pytest.importorskip("PIL.Image")
    import io
    im = PIL.new("RGB", size, fill)
    if rect:
        im.paste(rect_fill, rect)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_analyze_frame_blank_background_only():
    from x3d_mcp.tools.render import analyze_frame, frame_warning
    stats = analyze_frame(_png((320, 180), (10, 10, 12)))
    assert stats["status"] == "blank"
    assert stats["background_rgb"] == [10, 10, 12]
    assert stats["bbox"] is None
    assert "viewer fell" in frame_warning(stats)


def test_analyze_frame_ok_with_visible_object():
    from x3d_mcp.tools.render import analyze_frame, frame_warning
    stats = analyze_frame(_png((320, 180), (10, 10, 12), rect=(100, 50, 220, 130)))
    assert stats["status"] == "ok"
    assert stats["bbox"] == (100, 50, 220, 130)
    assert frame_warning(stats) == ""


def test_analyze_frame_sparse_for_tiny_object():
    from x3d_mcp.tools.render import analyze_frame, frame_warning
    # 8x8 px in a 320x180 frame is ~0.11% of pixels: present but tiny.
    stats = analyze_frame(_png((320, 180), (10, 10, 12), rect=(10, 10, 18, 18)))
    assert stats["status"] == "sparse"
    assert frame_warning(stats).startswith("NOTE")


def test_analyze_frame_ignores_dither_noise():
    from x3d_mcp.tools.render import analyze_frame
    # a one-level difference is below the tolerance and must not count
    stats = analyze_frame(_png((320, 180), (10, 10, 12), rect=(0, 0, 160, 180),
                               rect_fill=(11, 11, 13)))
    assert stats["status"] == "blank"


def test_analyze_frame_rejects_garbage():
    from x3d_mcp.tools.render import analyze_frame, frame_warning
    assert analyze_frame(b"not a png") is None
    assert frame_warning(None) == ""


def test_image_result_attaches_warning_only_when_needed():
    from x3d_mcp.tools.render import _image_result
    blank = _image_result(_png((320, 180), (10, 10, 12)))
    assert isinstance(blank, list) and len(blank) == 2
    ok = _image_result(_png((320, 180), (10, 10, 12), rect=(100, 50, 220, 130)))
    assert not isinstance(ok, list)


# ---- X_ITE script URL: pinned by default, overridable for offline hosts ----

def test_xite_url_is_pinned_not_latest():
    from x3d_mcp.tools.render import _xite_js_url, _XITE_VERSION
    url = _xite_js_url()
    assert "@latest" not in url
    assert f"x_ite@{_XITE_VERSION}/" in url
    assert url.endswith("/x_ite.min.js")


def test_xite_url_env_override(monkeypatch):
    from x3d_mcp.tools.render import _xite_js_url, _xite_page, _XITE_ENV
    monkeypatch.setenv(_XITE_ENV, "http://127.0.0.1:3000/x_ite.min.js")
    assert _xite_js_url() == "http://127.0.0.1:3000/x_ite.min.js"
    assert 'src="http://127.0.0.1:3000/x_ite.min.js"' in _xite_page(320, 240)
    monkeypatch.setenv(_XITE_ENV, "   ")
    assert "jsdelivr" in _xite_js_url()          # blank override falls back


# --- Issue #37 #14: the renderer must load a pinned X_ITE ------------------

def test_xite_cdn_is_pinned():
    import re
    from x3d_mcp.tools.render import _XITE_CDN_JS
    assert "@latest" not in _XITE_CDN_JS
    assert re.search(r"x_ite@\d+\.\d+\.\d+/", _XITE_CDN_JS), _XITE_CDN_JS
