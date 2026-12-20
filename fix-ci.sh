#!/usr/bin/env bash
# Fixes for the PR #54 CI failures. Run inside your clone on branch sync/upstream-main-2026-12-19.
# Edits files only. It does not commit or push; you review with `git diff`.
set -euo pipefail
python3 -I - <<'PY'
import pathlib, re, sys
def edit(path, fn):
    p = pathlib.Path(path)
    if not p.exists():
        print("skip (missing):", path); return
    s = p.read_text(); n = fn(s)
    if n == s: print("unchanged:", path)
    else: p.write_text(n); print("edited:", path)

# 1. minimum job: pyshacl 0.30 needs rdflib>=7.1.1, so rdflib==7.0.0 cannot resolve
edit("ci/minimum.txt", lambda s: s.replace("rdflib==7.0.0", "rdflib==7.1.1"))
edit("pyproject.toml", lambda s: s.replace('"rdflib>=7.0",', '"rdflib>=7.1.1",  # pyshacl 0.30 requires it', 1))

# 2. httpx is imported by the http and playground tests but was not in any extra CI installs
def dev(s):
    if '"httpx' in s.split("dev = [",1)[1].split("]",1)[0]: return s
    return s.replace('dev = [\n', 'dev = [\n    "httpx>=0.27",       # test_transfer_http, test_splat_http, playground tests\n', 1)
edit("pyproject.toml", dev)

# 3. ToolError lives in a different module on mcp 2.x
def te(s):
    old = "from mcp.server.fastmcp.exceptions import ToolError"
    new = ("try:\n    from mcp.server.fastmcp.exceptions import ToolError  # mcp 1.x\n"
           "except ImportError:\n    from mcp.server.mcpserver.exceptions import ToolError  # mcp 2.x")
    return s.replace(old, new, 1) if old in s and "mcpserver.exceptions" not in s else s
edit("tests/test_archive_access.py", te)

# 4. Dockerfile.test: playground/ was not copied, and the package is installed, so only /app is needed on the path
def df(s):
    if "COPY playground/" not in s:
        s = s.replace("COPY evaluation/ evaluation/\n", "COPY evaluation/ evaluation/\nCOPY playground/ playground/\n", 1)
    return s.replace("ENV PYTHONPATH=/app/src:/app", "ENV PYTHONPATH=/app")
edit("Dockerfile.test", df)
PY
echo
echo "Remaining 1.x-only imports (tell me what this prints):"
grep -rn "mcp.server.fastmcp" tests evaluation dataset playground --include=*.py || true
echo
git --no-pager diff --stat
