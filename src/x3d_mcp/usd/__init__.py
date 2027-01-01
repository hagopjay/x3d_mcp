"""X3D <-> OpenUSD SimReady: every X3D model as an NVIDIA Omniverse asset, and back.

    x3d_in    X3D document        -> Asset (model.py)       no pxr; x3d_doc parses, x3d_geometry, nurbs and polygon make triangles
    complete  Asset               -> masses, colliders and friction the file did not state, each one noted
    usd_out   Asset               -> USD folder, SimReady   needs usd-core
    usd_in    any USD file        -> Asset                  needs usd-core
    x3d_out   Asset               -> X3D 4.0 document       no pxr
    compare   Asset, Asset        -> what a round trip kept, measured
    judge     a USD folder        -> NVIDIA's simready-validate, run as a separate program
    trial     a USD file          -> a drop test on MuJoCo, built from the USD alone
    cross     the whole path in one call: to_usd, to_x3d, round_trip, annotate. __main__ is its command line

One Asset is the only thing the two formats share, so each side is read and written once and a round trip
compares two readings made by different code. Everything a format cannot carry is listed in Asset.lost;
everything the reader had to assume is listed in Asset.assumed. Nothing is dropped in silence.

docs/usd-simready.md is the guide. Install: pip install 'x3d-mcp[usd]'.
"""
from importlib.util import find_spec


def numpy_available() -> bool:
    return find_spec("numpy") is not None


def usd_available() -> bool:
    return numpy_available() and find_spec("pxr") is not None


INSTALL_HINT = "OpenUSD is not installed here. Run: pip install 'x3d-mcp[usd]'"
