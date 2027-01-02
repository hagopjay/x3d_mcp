# Geo-BIM tools: X3D, 3D Tiles 1.1 (CesiumJS) and IFC

Four tools (`src/tools/geo_bim.py`, logic in `src/x3d_utils/geotiles.py`, standard library only) carry an IFC model
that x3d.loom turned into X3D onto the globe as a 3D Tiles 1.1 tileset whose elements keep their IFC identity.

```
IFC4 --(x3d.loom ifc2x3d.py)--> X3D with MetadataSet name="IFC" per product
     --geo_place_x3d--> GeoLocation "GD" "WE" lat lon h(ellipsoidal)
     --(Blender + x3d-blender-io)--> glb, node extras keep the MetadataSets
     --ifc_features_glb--> glb with EXT_mesh_features + EXT_structural_metadata
     --tileset_from_geo_x3d--> tileset.json (ENU root, box from vertices)
     --tileset_inspect--> findings a schema validator cannot give
     --> CesiumJS: Cesium3DTileFeature.getProperty('globalId'), Cesium3DTileStyle on ifcClass
```

## Frames (the source of most bugs here)

- A 3D Tiles tile frame is **+X east, +Y north, +Z up**. glTF content is Y-up and a runtime turns it, so glTF
  (x, y, z) lands at (x, -z, y): east, up, south. A content box in the tile frame therefore has half axes
  (x extent, z extent, y extent). Writing it (x, y, z) is the "Y-up box" bug: invalid in space, valid to the
  validator. `tileset_inspect` reports it as `CONTENT_OUTSIDE_BOX` with a hint.
- `height` is above the **WGS84 ellipsoid**. In Blacksburg, VA, sea level is about 32 m above the ellipsoid.
- The root transform is column-major; columns are east, north, up, origin (ECEF metres).

## The property table

Class `IfcElement` (schema id `ifc4_x3d`), all STRING: `globalId`, `ifcClass`, `name`, `storey`, `status`,
`surface`, `role`, `pset`. One row per IfcProduct that owns geometry; `_FEATURE_ID_0` on every vertex is the row.
Storey comes from the caller (`storeys_json`), because ifc2x3d's MetadataSet does not carry it.
A column that is blank for every product is left out (the receipt's `columns` lists the ones written): glTF has no
empty buffer view, and CesiumJS cannot read one. `getProperty` then answers `undefined`.

## Checks and what they do not prove

`tileset_inspect` proves the frame is east-north-up at a plausible height and that the content fits its boxes.
It does not prove the model is at the right place: a lat/lon swap at a valid place, or a building 33 m too
high, passes it (x3d.loom's cesium-leg planted both). Render it in CesiumJS and look; the geo-bim demo's
probe compares CesiumJS picks with three.js raycasts and a pick off the building.
