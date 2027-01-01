"""An X3D XML document as a resolved node tree: USE, Inline, ProtoInstance and ROUTE already followed.

Nothing is fetched from the network, entities are never expanded, files are read only from the scene's own folder,
and the number of nodes a scene may unfold to is bounded (nested USE and prototypes can multiply without limit)."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from lxml import etree

MAX_NODES, MAX_DEPTH, MAX_INLINE = 4_000_000, 400, 16


@lru_cache(1)
def _roles() -> dict:
    from x3d_mcp.x3d_utils.x3duom import get_x3duom
    return {k: v.get("containerField") or "children" for k, v in get_x3duom().get_concrete_nodes().items()}


def strings(value) -> list:
    """MFString text to a list; one bare word is taken as a list of one."""
    if not value or not value.strip():
        return []
    q = re.findall(r'"((?:[^"\\]|\\.)*)"', value)
    return [re.sub(r"\\(.)", r"\1", s) for s in q] if q else [value.strip()]


def numbers(text) -> np.ndarray:
    if not text:
        return np.zeros(0)
    parts = text.replace(",", " ").split()
    try:
        return np.array(parts, dtype=float)
    except ValueError:
        try:
            return np.array([int(p, 16) if p.lower().startswith("0x") else float(p) for p in parts], dtype=float)
        except (ValueError, OverflowError):
            return np.array([np.nan])


class El:
    """One node. A USE shares the attributes and children of its target and keeps its own role."""
    __slots__ = ("tag", "a", "kids", "role", "target", "name")

    def __init__(self, tag, a, kids, role, target=None, name=""):
        self.tag, self.a, self.kids, self.role, self.target, self.name = tag, a, kids, role, target, name

    @property
    def uid(self) -> int:
        return id(self.target or self)

    @property
    def base(self) -> "El":
        return self.target or self

    def label(self) -> str:
        return f"{self.tag} {self.name}".strip()

    def kid(self, role):
        return next((k for k in self.kids if k.role == role), None)

    def of(self, *tags):
        return [k for k in self.kids if k.tag in tags]

    def nums(self, name, default="") -> np.ndarray:
        return numbers(self.a.get(name, default))

    def vec(self, name, default) -> np.ndarray:
        v = self.nums(name)
        return v if len(v) == len(default) and np.isfinite(v).all() else np.asarray(default, float)

    def num(self, name, default: float) -> float:
        v = self.nums(name)
        return float(v[0]) if len(v) and np.isfinite(v[0]) else default

    def flag(self, name, default: bool) -> bool:
        v = self.a.get(name)
        return default if v is None else v.strip().lower() in ("true", "1")

    def walk(self, seen=None):
        """This node and all below it, each once however often it is USEd (nested USE multiplies without end)."""
        seen = set() if seen is None else seen
        yield self
        if self.uid not in seen:
            seen.add(self.uid)
            for k in self.kids:
                yield from k.walk(seen)


def parse(data: bytes, **options):
    """XML from anyone. Big documents are allowed, so libxml2's own limit on entity expansion is off: a document that
    declares entities is refused instead, in whatever encoding it hides them."""
    data = data.lstrip(b"\xef\xbb\xbf")
    if b"\0" in data[:400]:
        data = data.decode("utf-16", "replace").encode()
    data = re.sub(rb"^\s*<\?xml[^>]*\?>", b"" if data.isascii() or _utf8(data) else rb"\g<0>", data, count=1).lstrip()
    start = re.search(rb"<X3D[\s>/]", data)
    if start is None:
        raise ValueError("not an X3D XML document: it needs an <X3D> root with a <Scene>")
    if re.search(rb"<!ENTITY", data[:start.start()]):
        raise ValueError("the document declares XML entities; they are not read")
    try:
        return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=True, **options))
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"not well-formed XML: {exc}") from None


def _utf8(data) -> bool:
    try:
        data.decode()
        return True
    except UnicodeDecodeError:
        return False


class _Scope:
    def __init__(self, base_dir, depth=0):
        self.defs, self.protos, self.externs, self.inlines, self.base, self.depth = {}, {}, {}, {}, base_dir, depth


class Document:
    def __init__(self, data, base_dir=None, lose=lambda what: None):
        self.lose = lose
        self.routes = []                                                 # (from El, field, to El, field)
        self.units = {}
        self.count = 0
        root = self._parse(data)
        scene = next((e for e in root.iter() if _tag(e) == "Scene"), None)
        if _tag(root) != "X3D" or scene is None:
            raise ValueError("not an X3D XML document: it needs an <X3D> root with a <Scene>")
        self.head = [(m.get("name").strip(), m.get("content") or "") for m in root.iter()
                     if _tag(m) == "meta" and m.get("name") and _tag(m.getparent()) == "head"]
        for u in root.iter():
            if _tag(u) == "unit":
                f = numbers(u.get("conversionFactor"))
                if len(f) == 1 and np.isfinite(f[0]) and f[0] > 0:
                    self.units[(u.get("category") or "").lower()] = float(f[0])
        self.scope = _Scope(Path(base_dir).resolve() if base_dir else None)
        self.scene = El("Scene", {}, self._children(scene, self.scope, None, 0), "scene")

    @staticmethod
    def _parse(data):
        if isinstance(data, str):
            data = data.encode()
        return parse(data, remove_comments=True, remove_pis=True)

    def _children(self, xml, scope, proto, depth, only=None):
        if depth > MAX_DEPTH:
            raise ValueError(f"the scene is nested more than {MAX_DEPTH} deep")
        out, links = [], []
        for c in xml:
            tag = _tag(c)
            if not tag:
                continue
            if tag == "ROUTE":
                links.append(c)
            elif tag == "ProtoDeclare":
                scope.protos[c.get("name")] = (c, scope)
            elif tag == "ExternProtoDeclare":
                scope.externs[c.get("name")] = c
            elif tag == "IMPORT":
                inner = scope.inlines.get(c.get("inlineDEF"))
                if inner and c.get("importedDEF") in inner.defs:
                    scope.defs[c.get("AS") or c.get("importedDEF")] = inner.defs[c.get("importedDEF")]
            elif tag not in ("IS", "EXPORT", "field", "fieldValue", "SourceCode"):
                out.extend(self._node(c, tag, scope, proto, depth))
        for r in links:
            a, b = scope.defs.get(r.get("fromNode")), scope.defs.get(r.get("toNode"))
            if a is not None and b is not None:
                self.routes.append((a.base, _bare(r.get("fromField")), b.base, _bare(r.get("toField"))))
        return out

    def _node(self, c, tag, scope, proto, depth):
        self.count += 1
        if self.count > MAX_NODES:
            raise ValueError(f"the scene unfolds to more than {MAX_NODES:,} nodes")
        role = c.get("containerField")
        if tag == "ProtoInstance":
            return self._instance(c, scope, proto, depth, role)
        role = role or _roles().get(tag, "children")
        if c.get("USE"):
            t = scope.defs.get(c.get("USE"))
            if t is None:
                self.lose(f"{tag} USE={c.get('USE')!r}: nothing earlier in the file has that DEF")
                return []
            return [El(t.tag, t.a, t.kids, role, t.base, t.name)]
        a = dict(c.attrib)
        el = El(tag, a, [], role, None, a.get("DEF", ""))
        extra = []
        if proto is not None:
            for link in c:
                if _tag(link) == "IS":
                    for k in link:
                        v = proto.get(k.get("protoField"))
                        if isinstance(v, str):
                            a[k.get("nodeField")] = v
                        elif v:
                            extra += [El(n.tag, n.a, n.kids, k.get("nodeField"), n.base, n.name) for n in v]
        el.kids = self._children(c, scope, proto, depth + 1) + extra
        if tag == "Inline":
            el.kids = [k for k in el.kids if k.role == "metadata"] + self._inline(c, a, scope)
        if el.name:
            scope.defs[el.name] = el
        return [el]

    # ------------------------------------------------------------------------------------------- Inline
    def _file(self, url, scope, what):
        """(bytes, folder) of the first url that names a file in the scene's folder."""
        urls = strings(url)
        for u in urls:
            u = u.split("#")[0]
            if not u or re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", u) or scope.base is None:
                continue
            p = (scope.base / u).resolve()
            if p.is_relative_to(self.scope.base) and p.is_file():
                return p.read_bytes(), p
        why = "no folder was given to look in" if scope.base is None else "not a file in the scene's folder; nothing is downloaded"
        self.lose(f"{what} {urls[0] if urls else '(no url)'}: {why}")
        return None, None

    def _inline(self, c, a, scope):
        if (a.get("load") or "true").strip().lower() == "false":
            return []
        if scope.depth >= MAX_INLINE:
            raise ValueError(f"Inline nested more than {MAX_INLINE} deep; does a file include itself?")
        data, path = self._file(a.get("url"), scope, "Inline")
        if data is None:
            return []
        if not data.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
            self.lose(f"Inline {path.name}: only X3D in its XML encoding is read")
            return []
        root = self._parse(data)
        scene = next((e for e in root.iter() if _tag(e) == "Scene"), None)
        inner = _Scope(path.parent, scope.depth + 1)
        if a.get("DEF"):
            scope.inlines[a["DEF"]] = inner
        if any(_tag(u) == "unit" and u.get("category") == "length" and numbers(u.get("conversionFactor"))[:1].tolist() not in ([], [1.0])
               for u in root.iter()):
            self.lose(f"Inline {path.name}: its own length unit (read as if it were the main file's)")
        return self._children(scene, inner, None, 1) if scene is not None else []

    # -------------------------------------------------------------------------------------------- PROTO
    def _instance(self, c, scope, proto, depth, role):
        if c.get("USE"):
            t = scope.defs.get(c.get("USE"))
            return [El(t.tag, t.a, t.kids, role or t.role, t.base, t.name)] if t is not None else []
        name = c.get("name")
        found = scope.protos.get(name) or self._extern(name, scope)
        if not found:
            self.lose(f"ProtoInstance {name}: no declaration for it")
            return []
        if depth > MAX_DEPTH // 4:
            raise ValueError(f"ProtoInstance {name}: nested too deep; does it contain itself?")
        decl, home = found
        values, body = {}, None
        for part in decl:
            if _tag(part) == "ProtoInterface":
                for f in part:
                    if _tag(f) == "field":
                        kids = self._children(f, home, None, depth + 1)
                        values[f.get("name")] = kids or f.get("value")
            elif _tag(part) == "ProtoBody":
                body = part
        for f in c:
            if _tag(f) == "fieldValue":
                kids = self._children(f, scope, proto, depth + 1)
                values[f.get("name")] = kids or f.get("value")
            elif _tag(f) == "IS" and proto is not None:
                for k in f:
                    values[k.get("nodeField")] = proto.get(k.get("protoField"))
        if body is None:
            return []
        inner = _Scope(home.base, home.depth)
        inner.protos, inner.externs = dict(home.protos), dict(home.externs)
        nodes = self._children(body, inner, values, depth + 1)[:1]        # only the first node of a body is drawn (4.4.4)
        for n in nodes:
            n.role = role or n.role
            if c.get("DEF"):
                n.name = c.get("DEF")
                scope.defs[n.name] = n
        return nodes

    def _extern(self, name, scope):
        c = scope.externs.get(name)
        if c is None:
            return None
        data, path = self._file(c.get("url"), scope, "ExternProtoDeclare")
        if data is None:
            return None
        root = self._parse(data)
        inner = _Scope(path.parent, scope.depth + 1)
        for d in root.iter():
            if _tag(d) == "ProtoDeclare" and _tag(d.getparent()) == "Scene":
                inner.protos[d.get("name")] = (d, inner)
        want = next((u.split("#", 1)[1] for u in strings(c.get("url")) if "#" in u), name)
        scope.protos[name] = inner.protos.get(want) or inner.protos.get(name) or next(iter(inner.protos.values()), None)
        return scope.protos[name]


def _tag(el) -> str:
    return etree.QName(el).localname if el is not None and isinstance(el.tag, str) else ""


def _bare(field) -> str:
    """set_translation and translation_changed are both the field translation."""
    f = field or ""
    f = f[4:] if f.startswith("set_") else f
    return f[:-8] if f.endswith("_changed") else f
