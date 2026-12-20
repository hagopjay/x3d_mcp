"""Geo-BIM tools: CesiumJS / 3D Tiles and IFC as first-class X3D citizens.

  geo_place_x3d          put a scene on the WGS84 ellipsoid (GeoLocation, Geospatial level 1)
  tileset_from_geo_x3d   a geo-placed X3D + its glb -> a 3D Tiles 1.1 tileset (ENU root, box from vertices)
  ifc_features_glb       a glb carrying x3d.loom's IFC MetadataSets -> EXT_mesh_features +
                         EXT_structural_metadata, so every IfcProduct is pickable and stylable by GlobalId
  tileset_inspect        the checks 3d-tiles-validator cannot make: where the root frame sits on Earth,
                         whether it is east-north-up, content outside its box (the Y-up box bug),
                         b3dm 8-byte alignment, feature tables

The pipeline these tools serve, end to end, is receipted in x3d.demo docs/demos/geo-bim/v1:
IFC4 -> (x3d.loom ifc2x3d) X3D -> geo_place_x3d -> (x3d-blender-io) glb -> ifc_features_glb ->
tileset_from_geo_x3d -> CesiumJS picks 111/111 IFC products, three.js agrees on 50 of 51 picks.

A tileset is valid when 3d-tiles-validator says so and right only when a runtime puts it where the X3D
says (x3d.loom found three planted wrong tilesets that all pass the validator). tileset_inspect narrows
that gap; it does not close it. Render it (CesiumJS) before calling the placement done.
"""

import json
from pathlib import Path

from x3d_mcp.mcp_compat import Context, FastMCP

from x3d_mcp.transfer.binary import resolve_bytes_input
from x3d_mcp.transfer.blobs import get_config, get_store, resolve_text, transport_is_http
from x3d_mcp.x3d_utils import geotiles


def _err(message) -> str:
    return json.dumps({"error": str(message)}, indent=2)


def _stdio() -> bool:
    return not (get_config().http or transport_is_http())


def register(mcp: FastMCP):

    @mcp.tool(structured_output=False)
    def geo_place_x3d(latitude: float, longitude: float, height: float, content: str = "", path: str = "",
                      blob_id: str = "", note: str = "") -> str:
        """Put an X3D scene on the Earth: wrap its content in GeoLocation (geoSystem "GD" "WE").

        `height` is metres above the WGS84 ELLIPSOID, not above sea level: near Blacksburg, VA the two differ by
        about 32 m, and confusing them floats or sinks a building in CesiumJS. Adds `component Geospatial 1`,
        sets profile Full and a `geo:placement` meta; WorldInfo, NavigationInfo and Background stay at the root;
        Viewpoints are dropped (add a GeoViewpoint). Returns the placed document and a summary. Validate it with
        validate_x3d + validate_semantic, then make its glb and call tileset_from_geo_x3d.

        Args:
            latitude: degrees north (-90..90). A value outside the range usually means latitude and longitude were swapped.
            longitude: degrees east (-180..180).
            height: metres above the WGS84 ellipsoid.
            content / path / blob_id: the X3D XML document, exactly one.
            note: free text appended to the geo:placement meta (e.g. "demonstration placement").
        """
        try:
            text, label = resolve_text(content, path, blob_id)
            doc, summary = geotiles.geo_place_x3d(text, latitude, longitude, height, note)
        except Exception as exc:  # parse errors, bad ranges: return them, never raise into the client
            return _err(exc)
        return json.dumps({"source": label, **summary, "document": doc}, indent=2)

    @mcp.tool(structured_output=False)
    async def tileset_from_geo_x3d(content_uri: str, x3d_content: str = "", x3d_path: str = "", x3d_blob_id: str = "",
                                   glb_path: str = "", glb_blob_id: str = "", out_path: str = "",
                                   ctx: Context = None) -> str:
        """Write a 3D Tiles 1.1 tileset.json for a geo-placed X3D scene and the glb made from it.

        The root transform is the east-north-up frame at the X3D GeoLocation's geoCoords (column-major, the
        same matrix as CesiumJS Transforms.eastNorthUpToFixedFrame); the box is computed from the glb's own
        vertices in the Z-up tile frame (glTF y-up turned: east = x, north = -z, up = y). One tile, REPLACE,
        geometricError = the content's diagonal. For many tiles, call it per tile and nest the results.

        Args:
            content_uri: the glb's URI as the tileset should reference it (e.g. "building.glb").
            x3d_content / x3d_path / x3d_blob_id: the geo-placed X3D (from geo_place_x3d), exactly one.
            glb_path / glb_blob_id: the glb, exactly one.
            out_path: stdio only; write tileset.json here instead of returning it.
        """
        try:
            text, _ = resolve_text(x3d_content, x3d_path, x3d_blob_id)
            lat, lon, h = geotiles.read_geolocation(text)
            glb, label = await resolve_bytes_input(glb_path, glb_blob_id, ctx)
            ts = geotiles.tileset_for_glb(lat, lon, h, glb, content_uri,
                                          extras={"geoCoords": [lat, lon, h], "generator_input": label})
            report = geotiles.inspect_tileset(ts)
        except Exception as exc:
            return _err(exc)
        result = {"geoCoords": [lat, lon, h], "root_frame": report.get("root_frame"), "findings": report["findings"]}
        if out_path:
            if not _stdio():
                return _err("out_path is for the stdio transport only")
            Path(out_path).expanduser().write_text(json.dumps(ts, indent=1))
            result["written"] = str(Path(out_path).expanduser())
        else:
            result["tileset"] = ts
        result["next"] = "load it in CesiumJS and look: a validator cannot tell a right tileset from a misplaced one"
        return json.dumps(result, indent=2)

    @mcp.tool(structured_output=False)
    async def ifc_features_glb(path: str = "", blob_id: str = "", out_path: str = "", storeys_json: str = "",
                               table_rows: int = 20, ctx: Context = None) -> str:
        """Make each IFC product in a glb a feature: EXT_mesh_features + EXT_structural_metadata.

        Input is a glb whose nodes carry x3d.loom's IFC MetadataSet in extras.x3d_transform_metadata (what
        x3d-blender-io writes for an ifc2x3d scene). Output: one glb, node transforms baked, primitives merged
        per material, a _FEATURE_ID_0 per vertex, and a property table (class IfcElement: globalId, ifcClass,
        name, storey, status, surface, role, pset). CesiumJS then picks a Cesium3DTileFeature whose
        getProperty('globalId') is the IFC GlobalId, and Cesium3DTileStyle can colour or hide by ifcClass.

        Over HTTP the glb goes to the blob store and the answer gives its blob_id; under stdio pass out_path.
        The answer carries a receipt (features, triangles in == out, nodes with no IFC owner) and the first
        `table_rows` rows of the table, never the binary.

        Args:
            path / blob_id: the source glb, exactly one.
            out_path: stdio only; where to write the new glb.
            storeys_json: optional JSON object {GlobalId: storey name} (e.g. from an IfcOpenShell export).
            table_rows: how many feature rows to include in the answer (0 for none).
        """
        try:
            data, label = await resolve_bytes_input(path, blob_id, ctx)
            storeys = json.loads(storeys_json) if storeys_json.strip() else None
            glb, receipt = geotiles.ifc_features_glb(data, storeys)
        except Exception as exc:
            return _err(exc)
        table = receipt.pop("table")
        result = {"source": label, **receipt, "bytes": len(glb), "table_head": table[:max(0, table_rows)]}
        if out_path:
            if not _stdio():
                return _err("out_path is for the stdio transport only")
            Path(out_path).expanduser().write_bytes(glb)
            result["written"] = str(Path(out_path).expanduser())
        else:
            try:
                meta = get_store().put(glb, media_type="model/gltf-binary", name="ifc-features.glb")
                result["blob_id"] = meta["blob_id"]
            except Exception as exc:
                return _err(f"no out_path and the blob store refused the result: {exc}")
        ok = receipt["mesh_nodes_without_ifc_owner"] == 0 and receipt["triangles_in"] == receipt["triangles_out"]
        result["verdict"] = "ok" if ok else "check: some geometry has no IFC owner"
        return json.dumps(result, indent=2)

    @mcp.tool(structured_output=False)
    def tileset_inspect(path: str = "", content: str = "", max_tiles: int = 2000) -> str:
        """Inspect a 3D Tiles tileset for the faults a schema validator passes.

        Reports where the root frame sits (lat, lon, ellipsoidal height), whether it is an orthonormal
        east-north-up frame at its own origin, tile count, depth, refine modes and volume kinds. With `path`
        (stdio) it also opens each local glb/b3dm: content that leaves its tile's box (with a hint when the box
        was written Y-up instead of the tile frame's Z-up), b3dm sections not on 8-byte boundaries, and
        EXT_structural_metadata feature counts and property names. verdict is ok, warning or error.

        Args:
            path: tileset.json on disk (stdio only); content files are read relative to it.
            content: tileset.json text instead (content files are then not checked).
            max_tiles: stop walking after this many tiles.
        """
        try:
            if path:
                if not _stdio():
                    return _err("path is for the stdio transport only; pass content")
                p = Path(path).expanduser()
                ts, base = json.loads(p.read_text()), p.parent
            elif content:
                ts, base = json.loads(content), None
            else:
                return _err("Provide `path` or `content`.")
            return json.dumps(geotiles.inspect_tileset(ts, base, max_tiles), indent=2)
        except Exception as exc:
            return _err(exc)
