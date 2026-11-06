"""X3D <-> MuJoCo bridge, contract x3d-mujoco/0.1, on MuJoCo's Python bindings.

A Python implementation of the browser prototype's contract (X3D-MuJoCo
Proto-Bridge 0.1), for agents:

- contract:  the contact-arm/1 profile (recipe validation, MJCF compilation
             byte-identical to the browser's compileRecipe, manifest).
- safety:    hardened XML parsing, MJCF screening, bounded ZIP reads.
- scene_io:  read bridge scenes and experiment packages; write packages.
- snapshot:  MJCF -> X3D 4.0 visual snapshot with a machine-readable loss report.
- sim:       simulate MJCF or a bridge scene/package; trial records in the
             browser's mujoco-observatory/trial-v1 shape.

Nothing here executes code from inputs, loads plugins named by inputs, or
reads files referenced by inputs.
"""

PROTOCOL = "x3d-mujoco/0.1"
