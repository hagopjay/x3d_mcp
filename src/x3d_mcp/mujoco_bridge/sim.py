"""Simulate an MJCF model on native MuJoCo and record a trial in the browser's trial-v1 shape.

Matches the browser engine's order of operations (src/mujoco/engine.ts and
trials.ts): reset (to a keyframe if given), attach the controller, mj_forward;
then for each step: controller, mj_step, mj_forward, sample. With the same
MuJoCo version, model and controller, the result agrees with the browser's
WASM build to a few ULP (tests/test_bridge_tools.py replays browser trials).
"""

from __future__ import annotations

import hashlib
import math
import time
from datetime import datetime, timezone

import mujoco
import numpy as np

from x3d_mcp.mujoco_bridge.contract import ARM_PD, parse_target
from x3d_mcp.mujoco_bridge.safety import clip_name
from x3d_mcp.mujoco_bridge.snapshot import compile_mjcf

MAX_STEPS = 100_000
MAX_SAMPLES = 25_001  # the browser records every step of a 5 s trial (2,501 samples)
DEFAULT_TIMEOUT_S = 30.0


def series(m) -> list[tuple[str, callable]]:
    """Telemetry columns, same ids and order as the browser's buildSeries (engine.ts)."""
    out: list[tuple[str, callable]] = []
    nm = lambda t, i: mujoco.mj_id2name(m, t, i) or ""  # noqa: E731
    for j in range(m.njnt):
        if len(out) >= 40:
            break
        qa, da, n = int(m.jnt_qposadr[j]), int(m.jnt_dofadr[j]), nm(mujoco.mjtObj.mjOBJ_JOINT, j)
        if int(m.jnt_type[j]) == mujoco.mjtJoint.mjJNT_FREE:
            out += [(f"qpos:{n}:z", lambda d, a=qa: d.qpos[a + 2]), (f"qvel:{n}:vz", lambda d, a=da: d.qvel[a + 2])]
        else:
            out += [(f"qpos:{n}", lambda d, a=qa: d.qpos[a]), (f"qvel:{n}", lambda d, a=da: d.qvel[a])]
    for i in range(m.nu):
        if len(out) >= 48:
            break
        n = nm(mujoco.mjtObj.mjOBJ_ACTUATOR, i)
        out += [(f"ctrl:{n}", lambda d, k=i: d.ctrl[k]), (f"force:{n}", lambda d, k=i: d.actuator_force[k])]
    for i in range(m.nsensor):
        if len(out) >= 56:
            break
        n, adr, dim = nm(mujoco.mjtObj.mjOBJ_SENSOR, i), int(m.sensor_adr[i]), int(m.sensor_dim[i])
        out += [(f"sens:{n}[{k}]", lambda d, a=adr + k: d.sensordata[a]) for k in range(min(dim, 3))]
    out += [("ncon", lambda d: d.ncon), ("niter", lambda d: d.solver_niter[0]),
            ("energy", lambda d: d.energy[0] + d.energy[1])]
    return [(clip_name(i), f) for i, f in out]


def _clamp(m, i: int, u: float) -> float:
    if m.actuator_ctrllimited[i]:
        lo, hi = m.actuator_ctrlrange[i]
        return min(hi, max(lo, u))
    return u


def make_controller(m, spec: dict | None):
    """Return (callable(d), implementation record). Specs: none | constant{ctrl} | arm-pd{target}."""
    spec = spec or {"type": "none"}
    kind = spec.get("type", "none")
    if kind == "none":
        return (lambda d: d.ctrl.__setitem__(slice(None), 0)), {"recipe": "none"}
    if kind == "constant":
        u = spec.get("ctrl", [])
        if not isinstance(u, list) or len(u) != m.nu or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in u):
            raise ValueError(f"constant controller: ctrl must be {m.nu} finite numbers (model.nu)")
        vals = np.array([_clamp(m, i, float(x)) for i, x in enumerate(u)])
        return (lambda d: d.ctrl.__setitem__(slice(None), vals)), {"recipe": "constant-v1", "ctrl": vals.tolist(),
                                                                   "clamp": "compiled actuator ctrlrange"}
    if kind == "arm-pd":
        target = parse_target(spec.get("target"))
        ids = []
        for j in ARM_PD["joints"]:
            jid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j)
            aid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_ACTUATOR, f"{j}_motor")
            if jid < 0 or aid < 0 or int(m.jnt_type[jid]) != mujoco.mjtJoint.mjJNT_HINGE:
                raise ValueError("arm-pd needs hinge joints 'shoulder', 'elbow' and motors '<joint>_motor' (contact-arm/1)")
            ids.append((int(m.jnt_qposadr[jid]), int(m.jnt_dofadr[jid]), aid))

        def ctrl(d):
            d.ctrl[:] = 0
            for i, (qa, da, aid) in enumerate(ids):
                d.ctrl[aid] = _clamp(m, aid, ARM_PD["kp"] * (target[i] - d.qpos[qa]) - ARM_PD["kd"] * d.qvel[da])
        impl = {k: ARM_PD[k] for k in ("recipe", "formula", "joints", "clamp")}
        return ctrl, {**impl, "settings": {"mode": "feedback", "manual": [], "target": target}}
    raise ValueError(f"unknown controller type {kind!r} (none | constant | arm-pd)")


def simulate(xml: str, steps: int = 500, keyframe: str = "", controller: dict | None = None,
             record_every: int = 50, timeout_s: float = DEFAULT_TIMEOUT_S, include_xml: bool = False) -> dict:
    """Run `steps` physics steps. Returns a trial record (schema mujoco-observatory/trial-v1 plus fields)."""
    if not isinstance(steps, int) or steps < 1 or steps > MAX_STEPS:
        raise ValueError(f"steps must be an integer in [1, {MAX_STEPS}]")
    if not isinstance(record_every, int) or record_every < 1:
        raise ValueError("record_every must be a positive integer")
    timeout_s = min(float(timeout_s), 120.0)
    m = compile_mjcf(xml)
    d = mujoco.MjData(m)
    key_name = None
    if keyframe:
        k = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_KEY, keyframe)
        if k < 0:
            raise ValueError(f"keyframe {clip_name(keyframe)!r} not found")
        mujoco.mj_resetDataKeyframe(m, d, k)
        key_name = keyframe
    else:
        mujoco.mj_resetData(m, d)
    mujoco.mj_forward(m, d)
    ctrl, impl = make_controller(m, controller)
    ctrl(d)
    mujoco.mj_forward(m, d)
    cols = series(m)
    every = max(record_every, math.ceil((steps + 1) / MAX_SAMPLES))
    start = {"keyframe": key_name or "qpos0", "disturbance_rad": 0, "qpos": d.qpos.tolist(), "qvel": d.qvel.tolist()}
    samples, peak_contacts, peak_frac, finite = [], 0, 0.0, True
    limits = [max(abs(m.actuator_ctrlrange[i][0]), abs(m.actuator_ctrlrange[i][1])) if m.actuator_ctrllimited[i] else 0
              for i in range(m.nu)]

    def sample(force=False, step=0):
        nonlocal peak_contacts, peak_frac
        peak_contacts = max(peak_contacts, int(d.ncon))
        for i, lim in enumerate(limits):
            if lim > 0:
                peak_frac = max(peak_frac, abs(float(d.ctrl[i])) / lim)
        if force or step % every == 0:
            # As the browser's sampleTelemetry: energy is off by default in MuJoCo, compute it for the trace.
            mujoco.mj_energyPos(m, d)
            mujoco.mj_energyVel(m, d)
            samples.append({"t": float(d.time), "v": [float(f(d)) for _, f in cols]})

    sample(force=True)
    t0, ran, truncated = time.monotonic(), 0, False
    for i in range(steps):
        ctrl(d)
        mujoco.mj_step(m, d)
        mujoco.mj_forward(m, d)
        ran = i + 1
        sample(force=(ran == steps), step=ran)
        if not (np.isfinite(d.qpos).all() and np.isfinite(d.qvel).all()):
            finite = False
            break
        if ran % 100 == 0 and time.monotonic() - t0 > timeout_s:
            truncated = True
            if samples[-1]["t"] != float(d.time):
                mujoco.mj_energyPos(m, d)
                mujoco.mj_energyVel(m, d)
                samples.append({"t": float(d.time), "v": [float(f(d)) for _, f in cols]})
            break
    dt = float(m.opt.timestep)
    trial = {
        "schema": "mujoco-observatory/trial-v1",
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "engineVersion": mujoco.__version__,
        "engineBuild": "native (MuJoCo Python bindings)",
        "modelSha256": hashlib.sha256(xml.encode("utf-8")).hexdigest(),
        "controller": impl.get("settings", {"mode": impl["recipe"]}),
        "controllerImplementation": impl,
        "start": start, "timestep": dt, "duration": ran * dt,
        "columns": [{"id": c, "label": c} for c, _ in cols],
        "sampleEvery": every, "samples": samples,
        "metrics": {"steps": ran, "peakContacts": peak_contacts, "peakControlFraction": peak_frac,
                    "finalQpos": d.qpos.tolist(), "finite": finite},
        "final": {"time": float(d.time), "qpos": d.qpos.tolist(), "qvel": d.qvel.tolist(),
                  "sensordata": d.sensordata[:256].tolist(), "ncon": int(d.ncon)},
        "truncated": truncated, "wallSeconds": round(time.monotonic() - t0, 4),
    }
    if include_xml:
        trial["xml"] = xml
    return trial
