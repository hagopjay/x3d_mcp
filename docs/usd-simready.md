# X3D to OpenUSD SimReady, and back

Every X3D model can also be an asset for NVIDIA Omniverse and Isaac Sim. The server writes the
[SimReady](https://docs.omniverse.nvidia.com/simready/latest/index.html) USD, reads it back with separate code, compares the two, and
hands the result to two outside judges: NVIDIA's own `simready-validate` and a drop test in MuJoCo. USD made elsewhere comes in the
same way.

## Quick start

```bash
pip install 'x3d-mcp[usd,bridge]'         # OpenUSD, and MuJoCo for the drop test
pip install 'x3d-mcp[simready]'           # NVIDIA's validator (Python 3.12 or 3.13)

python -m x3d_mcp.usd usd  model.x3d -o assets                  # writes assets/model/model.usd and assets/model-stage.usda
python -m x3d_mcp.usd x3d  assets/model/model.usd -o back       # writes back/model.x3d
python -m x3d_mcp.usd trip model.x3d                            # there and back, measured, nothing written
python -m x3d_mcp.usd usd  *.x3d -o assets --jobs 4             # a folder at once
```

Open `model-stage.usda` in Omniverse and press play: it holds a floor, a light, gravity and the asset. Use `model/model.usd` when
you build a scene of your own.

The validator may live in an environment of its own: set `X3D_MCP_SIMREADY_VALIDATE` to its program. Without it, or without MuJoCo,
the answer says that the check did not run. It never counts as a pass.

## The tools

| Tool | What it does |
|---|---|
| `x3d_to_usd` | Writes the SimReady USD, compares it with the X3D, and has both judges look at it |
| `usd_to_x3d` | Turns `.usd`, `.usda`, `.usdc` or `.usdz` into an X3D 4.0 document |
| `usd_round_trip` | X3D to USD to X3D to USD, with every difference listed and both values shown. Writes nothing |
| `simready_check` | Judges a USD that already exists |
| `simready_annotate_x3d` | Writes author, licence, category, masses, labels and more into the X3D file. Needs no OpenUSD |

Locally the tools take a `path` and write to `out_dir`. Over HTTP they take `content` or a `blob_id`, and the asset comes back as a
zip in the [blob store](transfer-layer.md).

## Reading the answer

- `simready`: NVIDIA's verdict. `passed`, the profile version, and `blocking` with each requirement that is not met.
- `read_back`: what the written file holds against what the source holds. `agrees` is false when anything moved.
- `trial`: the mass, whether it came to rest, and the deepest overlap, from an engine that saw only the USD.
- `assumed`: **what the file did not say and was filled in.** A guessed mass is named here, with the rule behind it.
- `not_carried`: what USD has no place for.
- `missing_facts`: what only the author can state. SimReady asks for an author, a licence, a category and a
  [Wikidata](https://www.wikidata.org) code. They are never invented.
- `next`: what to do about the above.

## What crosses

| X3D | USD |
|---|---|
| +Y up, any unit | +Z up, metres, kilograms. Local frames turn with the asset, so an upright body has no rotation on either side |
| Triangle, quad, strip and fan sets, IndexedFaceSet, ElevationGrid, Extrusion, and primitives | Triangle meshes with normals, texture coordinates and vertex colours |
| NURBS surfaces and the NURBS faces of a CADPart | One closed mesh per part. Neighbouring faces share their edge points, so there are no cracks |
| PhysicalMaterial, Material, TwoSidedMaterial, UnlitMaterial, textures | UsdPreviewSurface and OpenPBR, with the original picture bytes |
| RigidBody, CollidableShape, joints and motors | UsdPhysics, with one switch each for PhysX, Newton and MuJoCo |
| TimeSensor, interpolators, HAnim motion on Transforms | Time samples |
| Viewpoints, lights, Inline, ProtoInstance, USE | Cameras, lights, resolved content, instances of one mesh |
| Labels and `<meta>` facts | SemanticsLabelsAPI and asset metadata |

A scene in which nothing moves, such as a building, is written as scenery with mesh colliders. NVIDIA has no profile for scenery, so
it is judged by `Material 1.0.0`, which asks for sound units, looks and packaging. Everything else is judged by `Robotics-Prop`, from
the strictest version down.

A body's motion in X3D is found through the ROUTEs from its RigidBody to a Transform. When a scene has shapes but no RigidBody, it becomes one
body. `kind`, `mass`, `density` and `collider` steer that, and `only` takes one named node out of a larger scene.

## Where a file states each fact

This is draft 3 of the X3D SimReady profile. Draft 2 (metas and labels) still holds; draft 3 adds the physics, sensor and wrapper sets.
Everything here is ordinary X3D 4.0 metadata, so a file that uses it stays valid and other tools ignore what they do not know.

In `<head>`:

| `<meta name=...>` | Content |
|---|---|
| `creator` (or `author`), `license` (or `rights`) | Who made it, and on what terms |
| `simready:category`, `simready:qcode` | The kind of thing, in words and as a Wikidata code such as `Q1420` |
| `simready:asset_type` | Optional, such as `vehicle` |
| `simready:forward` | The X3D axis it faces: `+Z` (the default), `+X`, `-Z`, or three numbers |
| `simready:colorspace` | `srgb` or `linear`: how the colour numbers are meant. PhysicalMaterial is linear and Material is sRGB when nothing is said |
| `simready:features` | The capabilities the file claims, such as `rigid_bodies multibody` |
| `Image` | A picture beside the file, used as the thumbnail |

In a node's metadata, as a `MetadataSet` with this name:

| MetadataSet | On | Holds |
|---|---|---|
| `semantics:labels` | Any node, or WorldInfo for the whole | One MetadataString per taxonomy: `class`, `wikidata_qcode`, `material` ... |
| `simready:physics` | RigidBody | `kinematic` |
| | CollidableShape | `staticFriction`, `dynamicFriction`, `restitution`; `shape` (`hull` or `capsule`), `radius`, `height` |
| | RigidBodyCollection | `collisionShapesAreIn`: `body` when shapes are placed from the body rather than the world |
| | Joints | `kind`, `stiffness`, `damping`, `max_force`, `target_position`, `target_velocity`, `anchor` |
| `simready:nonvisual` | Appearance or its material | What lidar and radar see: `base`, `coating`, `attributes` |
| `simready` | Any node | Several of the sets above. A node has one metadata field, so two sets need a wrapper |

`massKg` and `density` as metadata on a part are read too, and part masses are added up into the body's.

```xml
<RigidBody DEF="Crate_body" mass="12">
  <MetadataSet containerField="metadata" name="simready:physics">
    <MetadataBoolean containerField="value" name="kinematic" value="false"/>
  </MetadataSet>
  <Transform USE="Crate" containerField="transform"/> ...
```

Joints that X3D has no node for are written as the nearest one that behaves the same: a fixed joint is a SliderJoint whose limits are
both 0. A joint to the world uses a `<RigidBody fixed="true"/>` that has no shape.

`validate_semantic` checks a file against this profile once it opts in with any `simready:` meta. The checks live in
`src/x3d_mcp/validation/simready_checks.py`.

## Limits

- Skinned HAnim skin is written in its rest pose. Joints and segments that move as Transforms keep their motion.
- Text, scripts, sensors, sound, particles, fog and volume rendering do not cross. Each one found is named in `not_carried`.
- Isaac Sim's own composition layout, MDL materials and grasp points for things wider than 10 cm are optional in the profiles used here
  and are listed under `optional_unmet` rather than written.
- A drop test shows that the masses, colliders and joints work together in one engine. It is not a measurement of the real thing.
- XML entities are refused, and a document whose reuse would unfold past 250,000 nodes or 40 million triangles is refused before the work starts.
- NURBS control points are read as already multiplied by their weights, as the CAD exporters write them and as the
  [X3D working group describes](https://web3d.org/pipermail/x3d-public_web3d.org/2020-May/012663.html). A rational surface
  from a tool that writes them otherwise would come out misshapen.

## How it is built

`src/x3d_mcp/usd/` holds one neutral model of an asset, one reader and one writer for each format, and nothing else that knows
about both. A round trip therefore compares two readings made by different code. `tests/test_usd_simready.py` also damages an asset in
17 ways and requires the comparison to notice each one. The other tests are `tests/test_usd_geometry.py` and `tests/test_usd_http.py`.
