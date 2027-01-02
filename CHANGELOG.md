# Changelog

## 0.1.0 (unreleased)

- Added semantic hints for MultiTexture and TextureCoordinateGenerator values that X3D 4.1 renamed with underscores. Each hint names the spelling for the scene's declared version.

### Authoring

- Added offline search of the Web3D Example Archives, per-scene MCP resources and a versioned research dataset with metadata, encoding links, validation checks and grouped splits.
- Added a scene-level SPARQL tool for inline Turtle and optional draft X3D 4.1 ontology queries. X3D 4.0 remains the default. Both ontologies are available as MCP resources.
- Added `speak_x3d`, which writes a talking HAnim head with sound from a sentence, on its own or inside a copy of an existing world. It needs a local Glassvoice checkout and Node.
- Added static HTML model documentation and Schematron validation through optional local Web3D stylesheets.
- Added checks for malformed URL fallbacks, out-of-range mesh indices, degenerate faces and repeated vertices. Runtime bindings are taken into account when testing mesh bounds.
- Fixed JSON generation, XML conversion, repeated animations, scene reparenting and cleanup of DEF, USE and ROUTE references. Invalid edits and cycles now produce errors.

### Validation

- Resolve ROUTEs in prototype scope and distinguish free-text names from XML tokens. Refreshed the Example Archives validation results for 2026.12.18.
- Report color-list diagnostics when libxml2 cannot complete schema validation. Partial checks never return a passing result.
- Pinned the bundled schemas, DTDs, X3DUOM, tooltip profile, JSON schema and ontologies to SHA-256 digests of the web3d.org copies. A weekly workflow proposes updates with test results.
- Updated the bundled X3D 4.0 and 4.1 schemas, DTDs, X3DUOM, tooltip profile and ontologies to the web3d.org copies of 21 December 2026. The 4.1 XSD renames MultiTexture and TextureCoordinateGenerator mode values with underscores, lets HAnimJoint contain any child node and treats InlineGeometry as geometry. Cube map textures are now single texture nodes. The 21 December copies also fix the problems reported in #49. The 4.0 ontology names node-valued fields `hasGeometry` and so on, as the 4.1 draft does. The bundled files are now unmodified, so XSD validation maps the XML Signature import to the bundled W3C copy.

### Cesium

- Fixed `ifc_features_glb`. A property that was blank for every product (the storey, unless the caller gives the map) was written as a buffer view of length 0, which is invalid glTF and made CesiumJS drop the table; the column is now left out, and the receipt lists `columns`. Texture coordinates, vertex colours, textures, samplers and images are kept (materials pointed at textures that were gone). `extensionsUsed` and `extensionsRequired` name only what the file still contains.

### Omniverse

- Added `x3d_to_usd`, `usd_to_x3d`, `usd_round_trip`, `simready_check` and `simready_annotate_x3d`, the `make_simready` prompt and the command line `python -m x3d_mcp.usd`. Every model can be written as a SimReady OpenUSD asset, read back, compared with its source, judged by NVIDIA's validator and dropped on a floor in MuJoCo. USD made elsewhere comes in the same way.
- The X3D SimReady profile is at draft 3. It adds the metadata sets `simready:physics`, `simready:nonvisual` and `simready`, and the metas `simready:forward` and `simready:colorspace`. Collision shapes are no longer judged as drawn ones when the file draws its shapes elsewhere.
- New extras: `usd` and `simready`. The Docker image includes `usd`.

### Installation and deployment

- Added the `x3d-mcp` command, `python -m x3d_mcp`, an installable wheel with standards data and a self-hosted HTTP container. The checkout launcher remains available.
- Requires Python 3.12+, MCP SDK 1.27.1 through 1.x and x3d.py 4.0.65.8 through 4.x.
- Isolated in-memory scenes by session. Disabled filesystem paths, PNG rendering and local stylesheet processing over HTTP. Restricted SPARQL to local graphs.
- Added tests for the minimum dependency versions, current compatible releases, headless rendering, packaged installations and the production Docker image.

The [deployment guide](DEPLOYMENT.md) explains self-hosting and the [tool reference](README.md#mcp-tools) describes optional dependencies.
