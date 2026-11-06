"""Untrusted-input handling shared by the bridge tools (THREAT-MODEL.md in the bridge repo).

Rules: refuse DTDs and entities before parsing; parse with entity resolution,
network and DTD loading off; cap sizes; refuse MJCF features that read files
or load native code; inflate ZIP members with a hard byte cap regardless of
what their headers claim.
"""

from __future__ import annotations

import re
import zipfile
import zlib
from io import BytesIO

from lxml import etree

MAX_XML_BYTES = 2_000_000
MAX_PACKAGE_BYTES = 2_000_000
MAX_MEMBER_BYTES = 5_000_000
MAX_TOTAL_BYTES = 12_000_000
MAX_BODIES = 200
MAX_GEOMS = 1_000
MAX_MESH_VERTICES = 50_000
MAX_NAME = 64

_DTD = re.compile(r"<!DOCTYPE|<!ENTITY", re.I)


class UnsafeInput(ValueError):
    """Raised when input is refused for safety reasons (message is safe to show)."""


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False,
        huge_tree=False, remove_comments=False, remove_pis=True,
    )


def parse_xml(text: str | bytes, label: str = "XML") -> etree._Element:
    """Parse untrusted XML: size cap, DTD/entity refusal before parsing, hardened lxml parser."""
    if isinstance(text, bytes):
        if len(text) > MAX_XML_BYTES:
            raise UnsafeInput(f"{label} exceeds {MAX_XML_BYTES} bytes")
        probe = text.decode("utf-8", errors="replace")
    else:
        if len(text.encode("utf-8")) > MAX_XML_BYTES:
            raise UnsafeInput(f"{label} exceeds {MAX_XML_BYTES} bytes")
        probe = text
    if _DTD.search(probe):
        raise UnsafeInput(f"{label}: DTD/entity declarations are refused")
    data = text.encode("utf-8") if isinstance(text, str) else text
    try:
        return etree.fromstring(data, _parser())
    except etree.XMLSyntaxError as exc:
        raise UnsafeInput(f"{label} is not well-formed: {exc}") from exc


# MJCF features that read files, pull in other documents, or load native code.
_MJCF_FORBIDDEN_TAGS = {"include", "plugin", "extension", "instance", "model"}
_MJCF_FILE_ATTRS = {"file", "fileright", "fileleft", "fileup", "filedown", "filefront", "fileback",
                    "meshdir", "texturedir", "assetdir", "content_type"}


def screen_mjcf(xml: str) -> etree._Element:
    """Parse MJCF safely and refuse includes, file references and plugins. Returns the parsed root."""
    root = parse_xml(xml, "MJCF")
    if root.tag != "mujoco":
        raise UnsafeInput("MJCF root element must be <mujoco>")
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag in _MJCF_FORBIDDEN_TAGS:
            raise UnsafeInput(f"MJCF <{el.tag}> is refused (it reads other files or loads native code)")
        bad = _MJCF_FILE_ATTRS.intersection(el.attrib)
        if bad:
            raise UnsafeInput(f"MJCF attribute {sorted(bad)[0]}= on <{el.tag}> is refused (file access)")
        if "plugin" in el.attrib:
            raise UnsafeInput(f"MJCF plugin reference on <{el.tag}> is refused")
    return root


def check_model_size(model) -> None:
    """Limits applied after compilation (counts are exact only once MuJoCo has compiled)."""
    if model.nbody > MAX_BODIES:
        raise UnsafeInput(f"model has {model.nbody} bodies; the limit is {MAX_BODIES}")
    if model.ngeom > MAX_GEOMS:
        raise UnsafeInput(f"model has {model.ngeom} geoms; the limit is {MAX_GEOMS}")
    if model.nmeshvert > MAX_MESH_VERTICES:
        raise UnsafeInput(f"model has {model.nmeshvert} mesh vertices; the limit is {MAX_MESH_VERTICES}")


def bounded_read(z: zipfile.ZipFile, name: str, cap: int = MAX_MEMBER_BYTES) -> bytes:
    """Read one ZIP member, stopping at `cap` bytes of *actual* output (headers are not trusted)."""
    try:
        info = z.getinfo(name)
    except KeyError as exc:
        raise UnsafeInput(f"Missing package member {name}") from exc
    if info.file_size > cap:
        raise UnsafeInput(f"Package member {name} declares {info.file_size} bytes; the limit is {cap}")
    out = bytearray()
    try:
        with z.open(info) as fh:
            # zipfile stops at the declared size and then checks the CRC, so a header that
            # under-declares a member fails as corrupt instead of inflating; the cap is a second guard.
            while chunk := fh.read(65536):
                out += chunk
                if len(out) > cap:
                    raise UnsafeInput(f"Package member {name} inflates past {cap} bytes")
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise UnsafeInput(f"Package member {name} is corrupt or its header lies about its size ({exc})") from exc
    return bytes(out)


def open_package(data: bytes) -> zipfile.ZipFile:
    if len(data) > MAX_PACKAGE_BYTES:
        raise UnsafeInput(f"Experiment package exceeds {MAX_PACKAGE_BYTES} bytes")
    try:
        z = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnsafeInput(f"Not a ZIP package: {exc}") from exc
    total = sum(i.file_size for i in z.infolist())
    if total > MAX_TOTAL_BYTES:
        raise UnsafeInput(f"Package declares {total} bytes uncompressed; the limit is {MAX_TOTAL_BYTES}")
    return z


def clip_name(name: str | None) -> str:
    """Names from input go into agent-visible JSON: cap their length."""
    if not name:
        return ""
    return name if len(name) <= MAX_NAME else name[:MAX_NAME] + "…"
