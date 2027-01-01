"""NVIDIA's own verdict: runs simready-validate as a separate program and reads its report.

The validator is optional and large. Install it anywhere (pip install 'x3d-mcp[simready]', or in its own environment with
X3D_MCP_SIMREADY_VALIDATE set to the program). Without it the answer says so; it is never replaced by a guess."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROFILE = "Robotics-Prop"
SCENERY = ("Material", "1.0.0")                                           # nothing moves: NVIDIA has no profile for scenery; this one asks for sound units, looks and packaging
VERSIONS = ("5.0.0", "4.0.0", "3.2.0", "3.1.0")                            # strictest first
INSTALL = ("NVIDIA's simready-validate is not installed. pip install 'x3d-mcp[simready]' (Python 3.12 or 3.13), or set "
           "X3D_MCP_SIMREADY_VALIDATE to the program in another environment.")


def program() -> str | None:
    p = os.environ.get("X3D_MCP_SIMREADY_VALIDATE")
    if p:
        return p if Path(p).is_file() and os.access(p, os.X_OK) else None
    here = Path(sys.executable).parent / "simready-validate"
    return str(here) if here.is_file() else shutil.which("simready-validate")


def judge(usd, *, profile=PROFILE, version="auto", timeout=300) -> dict:
    """{"available", "passed", "profile", "version", "blocking": {requirement: [messages]}, "optional_unmet": {...}, "tried"}.

    version "auto" starts with the strictest and goes down to the first that passes; when none does, the blocking list is
    that of the strictest."""
    exe = program()
    if exe is None:
        return {"available": False, "passed": None, "why": INSTALL}
    usd = Path(usd).resolve()
    if not usd.is_file():
        raise ValueError(f"no such file: {usd}")
    if version == "auto" and profile != PROFILE:
        raise ValueError(f"version auto knows {PROFILE} only; name a version for {profile}")
    first, tried = None, []
    for v in VERSIONS if version == "auto" else (version,):
        r = _run(exe, usd, profile, v, timeout)
        tried.append({"version": v, "passed": r["passed"]})
        first = first or r
        if r["passed"] or r["passed"] is None:
            return {**r, "tried": tried} if r["passed"] or first is r else {**first, "tried": tried}
    return {**first, "tried": tried}


def _run(exe, usd, profile, version, timeout) -> dict:
    with tempfile.TemporaryDirectory(prefix="simready-") as d:
        out = Path(d) / "report.json"
        try:
            p = subprocess.run([exe, "--profile", profile, "--version", version, str(usd), "--output", str(out)], cwd=d, capture_output=True, text=True,
                               timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {"available": True, "passed": None, "profile": profile, "version": version, "why": f"the validator did not finish in {timeout} s"}
        except OSError as exc:
            return {"available": False, "passed": None, "why": f"{exe} could not be started: {exc}"}
        try:
            data = next(iter(json.loads(out.read_text()).values()))
            features = data["features_summary"]
        except (OSError, ValueError, StopIteration, KeyError, AttributeError):
            tail = (p.stderr or p.stdout).strip().splitlines()[-6:]
            return {"available": True, "passed": None, "profile": profile, "version": version, "why": "the validator gave no report: " + " | ".join(tail)[:800]}
    block, soft = {}, {}
    for name, f in features.items():
        if f.get("passed"):
            continue
        said = f.get("requirement_messages") or "{}"
        said = json.loads(said) if isinstance(said, str) else said
        for req, messages in (said or {name: ["failed"]}).items():
            (block if f.get("blocking_failure") else soft).setdefault(req.rsplit("simready.", 1)[-1], []).extend(messages)
    trim = lambda d: {k: [m[:400] for m in dict.fromkeys(v)][:5] + ([f"and {len(set(v)) - 5} more"] if len(set(v)) > 5 else []) for k, v in d.items()}  # noqa: E731
    return {"available": True, "passed": p.returncode == 0 and not block, "profile": profile, "version": version,
            "validator": data.get("simready_validate_version"), "features_met": sum(bool(f.get("passed")) for f in features.values()),
            "features": len(features), "blocking": trim(block), "optional_unmet": trim({k: v for k, v in soft.items() if k not in block})}
