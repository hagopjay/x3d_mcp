# x3d_mcp

The x3d_mcp project provides a [Model Context Protocol (MCP)](https://en.wikipedia.org/wiki/Model_Context_Protocol) server for generating, validating, and converting valid X3D content using assets and tools developed for the official X3D International Standards.
The final-draft paper *[x3d_mcp: A Model Context Protocol Server for AI-Assisted X3D
Authoring](https://github.com/Web3DConsortium/x3d_mcp/blob/main/docs/Model_Context_Protocol__MCP__for_Machine_Aided_X3D_Authoring.pdf)* by Nikhil Narra, Rick Lentz, Nicholas Polys, and Don Brutzman 
describes project motivation and details, and has been accepted for publication at the [Web3D 2026 Conference](https://web3d.siggraph.org/2026) (October 13-15, 2026, Doha, Qatar).  Comments are always welcome!

[Extensible 3D (X3D) Graphics](https://www.web3d.org/x3d/what-x3d) is the open, royalty-free International Standard for publishing, viewing, printing, and archiving interactive 3D models on the Web. X3D further supports the Humanoid Animation (HAnim) Standard which includes full-fidelity representations for articulated skeleton and skin of the human body.  These are powerful capabilities. 

More information can be found at [MCP Specification](https://modelcontextprotocol.io/docs/2026-07-28/getting-started/intro) page, sponsored by [Linux Foundation](https://lfprojects.org).

This project supports the [AI with X3D Special Interest Group](https://www.web3d.org/working-groups/ai-x3d) of the [Web3D Consortium](https://www.web3d.org), merging capabilities from [ricklentz/x3d_mcp](https://github.com/ricklentz/x3d_mcp) and [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). Unless otherwise indicated for specific contributions, the default open-source license is the BSD-style [Web3D Consortium Open-Source License](https://www.web3d.org/license).

## Overview

x3d_mcp exposes X3D capabilities to LLMs via the Model Context Protocol (MCP). It generates spec-compliant X3D scenes in XML, JSON, and ClassicVRML encodings, with full validation against the ISO/IEC 19775 standard.

LLMs have spatial and visual understanding of 3D space. X3D (Extensible 3D) provides a declarative, XML-based means to express that understanding as valid, interoperable 3D content. This server bridges the two.

## Quickstart

**Prerequisites:** Python 3.12+, [uv](https://docs.astral.sh/uv/), git

```bash
git clone https://github.com/Web3DConsortium/x3d_mcp.git
cd x3d_mcp
uv sync
```

To verify the server starts correctly:

```bash
uv run python src/server.py
```

The default transport is stdio: the server is designed to be launched as a subprocess by an MCP client, not run standalone. See the client configuration sections below.

### Streamable HTTP transport

Set `MCP_TRANSPORT=streamable-http` to serve remote MCP clients over HTTP instead:

```bash
MCP_TRANSPORT=streamable-http PORT=8000 uv run python src/server.py
```

The MCP endpoint is `/mcp`; `/` returns a small server info card and `/pulse` is a dependency-free health check for hosting platforms. Two safeguards apply under HTTP: each connected session gets its own granular scene state (concurrent clients cannot see or mutate each other's scenes), and file-path tool inputs are disabled (inline content only) so remote callers cannot read files from the server's filesystem. The production `Dockerfile` runs this mode by default.

### MCP Inspector

Test the server interactively using the MCP Inspector (bundled with the `mcp[cli]` dependency):

```bash
uv run mcp dev src/server.py
```

This opens a web UI where you can call each tool, inspect input schemas, and view responses — useful for verifying your setup before connecting a client.

## Client Configuration

### Claude Desktop

Add to your `claude_desktop_config.json`:
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "x3d": {
      "command": "uv",
      "args": ["run", "python", "src/server.py"],
      "cwd": "/absolute/path/to/x3d_mcp"
    }
  }
}
```

Replace `/absolute/path/to/x3d_mcp` with the actual path to this repository. Restart Claude Desktop after saving.

### Claude Code

Run this command from your terminal to register the server globally:

```bash
claude mcp add x3d -- uv run --directory /absolute/path/to/x3d_mcp python src/server.py
```

Or add it manually to `~/.claude/mcp.json`:

```json
{
  "mcpServers": {
    "x3d": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/x3d_mcp", "python", "src/server.py"]
    }
  }
}
```

### Cursor

Add to `.cursor/mcp.json` in your project root (create the file if it doesn't exist):

```json
{
  "mcpServers": {
    "x3d": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/x3d_mcp", "python", "src/server.py"]
    }
  }
}
```

Using `--directory` is more reliable than `cwd` for paths containing spaces. If Cursor cannot find `uv`, use its full path (e.g. `/opt/homebrew/bin/uv` on macOS).

### Other MCP Clients

Any client that supports the MCP stdio transport can connect to this server. Use the following command:

```
uv run --directory /absolute/path/to/x3d_mcp python src/server.py
```

## Design Decisions

### Language: Python

- **`x3d.py`** (PyPI `x3d` v4.0.65.5, BSD-3) -- official Web3D Consortium package, auto-generated from X3DUOM
- **`lxml`** -- XSD and ISO-Schematron validation, 42x faster than pure-Python alternatives
- **`FastMCP`** (PyPI `mcp`) -- official Anthropic MCP SDK, decorator-based tool registration
- All dependencies are BSD/MIT licensed. Project uses [Web3D Consortium Open-Source License](https://www.web3d.org/license).

### Two Operating Modes

**Workflow Mode** -- high-level tools for end-to-end scene generation. The LLM describes what it wants; the server handles construction, validation, and serialization. Fewer tool calls, higher reliability.

**Granular Mode** -- low-level tools for node-by-node scene construction. The LLM builds the scene graph incrementally: create nodes, set fields, add children, define routes. Full control for complex or iterative workflows.

Both modes validate output before returning it.

### JSON Conversion

JSON and ClassicVRML encoding uses `x3d.py`'s built-in `.JSON()` and `.VRML()` serialization methods. These are auto-generated from X3DUOM and produce spec-compliant output directly. The Web3D Consortium's `X3dToJson.xslt` is XSLT 2.0, which is incompatible with lxml (XSLT 1.0 only), so we use the native Python serialization instead.

### Validation Pipeline

Four layers, matching the X3D specification's own validation hierarchy:

1. **Type checking at generation time** -- `x3d.py` enforces field types, ranges, and enumerations during scene construction
2. **XSD validation** -- `lxml.etree.XMLSchema` against the bundled schema matching the document's `version` attribute: `x3d-4.0.xsd` for 4.0 (ratified), `x3d-4.1.xsd` for 4.1 (draft) and for documents with no version. X3D 3.x documents are checked against 4.0 (a superset of 3.3). When validation fails because a node exists only in a later version, the result's `notes` name the node and the version that has it (e.g. "EnvironmentLight ... added in X3D 4.1").
3. **JSON Schema validation** -- `jsonschema.Draft202012Validator` against `x3d-4.0-JSONSchema.json` (Web3D Consortium, 364 `$defs`). Catches misspelled keys (`head`/`meta`/etc.), unknown node names inside `Scene`, missing required fields (`encoding`, `@version`, `@profile`, `Scene`), and wrong-type values. Web3D has not yet published a 4.1 JSON Schema, so the 4.0 schema is bundled in the meantime.
4. **Semantic checks** -- imperative Python checks for authoring-level bugs XSD cannot express: nodes outside the declared profile and `<component>` statements (ISO/IEC 19775-1 clause 7.2.5; membership comes from the X3DUOM profile and componentInfo data, and the report lists the component statements that would fix it), missing geometry/appearance on Shapes, empty grouping nodes, duplicate DEFs, USE/DEF consistency (a DEF named by a ROUTE, IMPORT or EXPORT counts as used) and USE-before-DEF ordering, wrong or defaulted containerField (with the canonical field suggested), more than one node filed in an SFNode field (two Material nodes in one Appearance pass the XSD; the X3DUOM field type decides), ROUTE field/access-type/type validity (honoring Script and ProtoInstance declared interfaces and the spec's set_X/X_changed aliases), interpolator key/keyValue length mismatches, naming conventions (periods and hyphens in DEF/USE/name values), and missing Viewpoints. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp) (Nikhil Narra, Nicholas Polys -- Virginia Tech / Web3D Consortium).

### X3DUOM as Foundation

The `X3dUnifiedObjectModel-4.1.xml` (X3DUOM) is the single source of truth for all 267 concrete nodes (new in 4.1: EnvironmentLight, FontLibrary, GaussianSplats, HAnimPose, InlineGeometry, RenderedTexture, Tangent), abstract types, simple types, and statements. The X3D Ontology (`X3dOntology4.0.ttl`) is bundled alongside it, backing SPARQL queries over the type system that the flat X3DUOM index cannot answer (see Semantic Query Tools). It is parsed at build time to generate:

- Node/field metadata lookup tables
- containerField mapping rules
- Enumeration value sets
- Default value tables
- Inheritance hierarchy

## Architecture

```
x3d_mcp/
  src/
    server.py              # FastMCP server, tool registration
    tools/
      workflow.py          # High-level scene generation tools
      granular.py          # Low-level node manipulation tools
      validate_tool.py     # Validation MCP tool wrappers
      convert.py           # Encoding conversion (XML, JSON, VRML)
      query.py             # Node/field metadata queries
      render.py            # X3DOM HTML pages + X_ITE render-to-PNG (optional playwright)
      scene_ops.py         # Scene CRUD: modify, remove, move nodes
      animate.py           # Animation chain generation (TimeSensor + Interpolator + ROUTE)
      semantics.py         # SPARQL query tools over the bundled X3D Ontology
      semantic_web.py      # scene_to_rdf, sparql_scene, shacl_validate, rdf_infer, ontology_vs_gate
      scene_brief.py       # scene_brief (a thin wrapper over x3d_utils/scene_brief.py)
      scene_evidence.py    # scene_evidence (a thin wrapper over x3d_utils/scene_evidence.py)
      splats.py            # splat_inspect, splat_chunk (optional numpy)
      geo_bim.py           # geo_place_x3d, tileset_from_geo_x3d, ifc_features_glb, tileset_inspect
      prompts.py           # MCP prompts for guided workflows
    x3d_utils/
      scene.py             # Scene graph state management
      x3duom.py            # X3DUOM parser, node/field metadata
      tooltips.py          # X3D-Edit tooltip overlay for enriched descriptions
      geotiles.py          # WGS84/ENU, glb io, 3D Tiles boxes, IFC -> EXT_structural_metadata (stdlib only)
      ontology.py          # rdflib loader for the X3D Ontology (4.0 default, 4.1 by document version)
      scene_rdf.py         # X3D -> Turtle by the X3dToTurtle.xslt conventions (xpath_mini.py evaluates its rules)
      semantic_web.py      # Scene graphs, guarded SPARQL, SHACL, inference, map vs gate, instrument
      scene_brief.py       # The budgeted, trust-tiered scene brief (pure functions)
      scene_evidence.py    # Claims about a scene's values checked against their sources (pure functions)
      x3dtrace.py          # The quote-find-compare-locate engine, vendored from x3d.ML (stdlib only; NOTICE-x3dtrace.md)
      source.py            # Inline-content / file-path input resolver
    transfer/              # Blob store and routes (blobs.py, routes.py); SPZ/PLY readers, chunker, inspector (spz.py, ply.py, chunk.py, inspect_splats.py)
    validation/
      validate.py          # XSD + JSON validation pipeline
      data_checks.py       # Cross-field, reference and file checks matched to the glTF-Validator code list
      usd_checks.py        # Mesh, physics and file checks answering OpenUSD, Omniverse Asset Validator and SimReady rules
      simready_checks.py   # The X3D SimReady profile (opt-in): provenance, thumbnail, metres, mesh form, body counts, semantic labels
      simready_vocab.py    # Closed label vocabularies for it, generated from the pinned SimReady rulebook (tests/build_simready_vocab.py)
      inert_checks.py      # Wired legally, does nothing: sensors with nothing to sense, clocks that never start, outputs routed nowhere
      plays_checks.py      # Legal, plays or draws wrong: swapped drag limits, uncalled Script functions, inside-out meshes, unlit scenes, ...
      model_checks.py      # Read from the object model: a vector or array value outside its stated range, a string not in its closed list, a node switched off for good, a low end above its high end, a file of the wrong kind, a media clock set in 1970, a second background nothing can bind
      court4_checks.py     # From blind court 4's misses: a drag hit point used as a position, browser key codes for action keys, a follower fed through set_value, bind on press and release, a USE with fields of its own, a set entry left as metadata
      semantic.py          # Layer 4 semantic checks (DEF/USE, ROUTE validity and order, colour range, H-Anim names, containerField, naming, ...)
      listvalues.py        # Linear-time reading of numeric field values, for when libxml2's pattern engine gives up
      oversize.py          # What validate_xml does when libxml2's 10 MB start-tag limit stops a scene
      splat_arrays.py      # Vectorised GaussianSplats array checks for that case
      autofix.py           # containerField autofixer
      schemas/             # Bundled x3d-4.1.xsd, x3d-4.1.dtd, X3DUOM 4.1, X3dOntology4.0.ttl and 4.1.ttl,
                           # X3dToTurtle-tables.json, shapes/x3d-core.shacl.ttl
  dataset/
    schema.py              # Canonical training example schema, normalization
    normalize.py           # JSONL schema normalization CLI
    validate_schema.py     # JSONL schema validation CLI
    augment.py             # Tunable augmentation pipeline CLI
    filter.py              # Dataset filter/split by source and token budget
    generate.py            # Numeric sequence example generator CLI
    generators/
      numeric_sequences.py # IndexedFaceSet, Extrusion, Interpolator generators
  tests/
  evaluation/              # Ontology-vs-XSD cross-validation, validation-level ablation harness
  output/
    logs/                  # Container logs per issue number
  docs/                    # Research and reference documentation
  Dockerfile               # Production HTTP server image
  Dockerfile.test          # Pytest image (used by docker-compose)
  docker-compose.yml
  pyproject.toml
  README.md
```

## MCP Tools

### Workflow Tools

| Tool | Description |
|------|-------------|
| `create_scene` | Generate a complete X3D scene from a natural language description. Returns validated X3D in the requested encoding (xml, json, vrml). |
| `create_geometry` | Generate a single geometric object with material, transform, and optional animation. |
| `compose_scene` | Combine multiple objects, lights, viewpoints, and backgrounds into a complete scene. |

### Granular Tools

| Tool | Description |
|------|-------------|
| `create_node` | Create an X3D node by type name. Returns a node handle for further manipulation. |
| `set_field` | Set a field value on a node (with type validation). |
| `add_child` | Add a child node to a parent (validates containerField rules). Optional `container_field` places the child in a non-default parent field, e.g. `baseTexture` or `skeleton`. |
| `add_route` | Create a ROUTE between two node fields (validates field existence and type compatibility). |
| `def_node` | Assign a DEF name to a node. |
| `use_node` | Reference a previously DEF'd node via USE. |
| `remove_node` | Remove a node from the scene graph. |
| `get_scene` | Serialize the current scene state to X3D (xml, json, or vrml). |
| `reset_scene` | Clear all nodes and reset the scene to empty state. |

### Validation Tools

| Tool | Description |
|------|-------------|
| `validate_x3d` | Validate an X3D document (XML or JSON) against the XSD schema. Accepts inline `content` or a `path` (stdio transport only). Returns pass/fail with detailed error messages. |
| `validate_current_scene` | Validate the current granular scene -- both the XSD schema check and the semantic checks. |
| `x3d_json_schema` | A node-restricted X3D 4.0 JSON Schema for structured output / constrained decoding: name the scene nodes (`nodes="Transform,Shape,Box"` or `preset="starter"`), get a schema of a few KB instead of the 503 KB full file. Documents that satisfy it also pass `validate_x3d` with `encoding="json"`. See `src/validation/llm_schema.py`. |
| `validate_semantic` | Run semantic checks beyond XSD: profile and component conformance (with the component statements to add), Shape completeness, empty groups, duplicate DEFs, USE/DEF consistency and ordering, containerField correctness, one node per SFNode field (`sfnode-multiple`), geodetic latitude and longitude in range (`geo-coordinate-range`), ROUTE validity (including Script/ProtoInstance interfaces, IMPORT names and set_X/X_changed aliases), ROUTE order (a ROUTE must follow the nodes it names, in the same scope), colour components outside 0..1 (including the cases the XSD patterns let through), H-Anim 2.0 joint and segment names (1.x aliases, prefixes, case variants), interpolator key lengths, naming conventions, missing Viewpoints, and the data checks matched to the Khronos glTF-Validator (USE type and cycles, per-vertex counts, face sizes, declared bounds, unit normals and rotation axes, clip distances, texture mappings, H-Anim skin weights; see `docs/GLTF-VALIDATOR-PARITY.md`), and the checks answering the USD rulebooks (manifold edges, zero-area faces, normals against the winding, unused and colocated points, coordinate precision, coincident shapes, rigid-body inertia, shared bodies, joint loops, colliders and their overlaps; see `docs/USD-VALIDATION-PARITY.md`), and OrientationInterpolator steps that play the other way, never turn, or sit on a half turn (`docs/ORIENTATION-STEPS.md`). Returns a markdown report. |
| `autofix_x3d` | Rewrite wrong or defaulted containerField values to the canonical field and return the corrected document. |
| `repair_x3d` | Apply every fix the validators name and return the repaired document: containerField corrections, a missing profile or version, the version raised to the lowest one that has every node used, the `<component>` statements the profile check asks for, DOCTYPE and schema location updated, the `https` XMLSchema-instance namespace corrected. Returns the list of changes with reasons, what is left for a human (`unfixable`), and the re-validation of the result. |

### Conversion Tools

| Tool | Description |
|------|-------------|
| `convert_x3d` | Convert X3D between encodings. Reads xml or json (the X3D JSON encoding, as in `x3d-4.0-JSONSchema.json`) and writes xml, json or vrml. XML input goes through x3d.py, which can drop elements it has no class for; JSON input is converted to XML by the server's own writer, which keeps the scene as written (vrml is refused, naming the elements, when x3d.py would drop any). Takes `blob_id` and `return_mode` (see `docs/transfer-layer.md`). |
| `x3d_generation_schema` | A strict, small JSON Schema (about 30 to 50 KB for a profile) for generating a scene as JSON under a provider's schema-constrained decoding: closed objects, real field names, enumerated values, vector lengths. A first filter only: convert with `convert_x3d(from_encoding="json")`, then `validate_x3d` and `validate_semantic` decide. |

### Query Tools

| Tool | Description |
|------|-------------|
| `list_nodes` | List available X3D nodes, optionally filtered by component. |
| `describe_node` | Get full field definitions for a node type: field names, types, defaults, ranges, access types. |
| `list_components` | List all X3D components with their support levels. |
| `list_profiles` | List available profiles and their component requirements. |

### Semantic Query Tools

Backed by the bundled X3D Ontology (`X3dOntology4.0.ttl`, 17,736 triples, parsed via rdflib at first use). Ontology answers are advisory; XSD and semantic validation remain ground truth.

| Tool | Description |
|------|-------------|
| `query_ontology` | Run a SPARQL SELECT or ASK query against the X3D Ontology. Standard prefixes (x3d, owl, rdf, rdfs, dcterms, and `sc` for the optional spatial-cognition extension) are pre-declared. `include_extensions=true` also queries any [extension ontologies](#optional-extension-ontologies). |
| `node_parents` | List the node types whose fields may legally contain a given node type, naming the admitting field -- a relationship query the X3DUOM index cannot answer. |
| `describe_ontology_term` | Describe an ontology class or property: labels, super/sub classes and properties, domains, ranges, inverses. |

#### Optional extension ontologies

Extra Turtle ontologies can be loaded into a graph that is **separate** from the bundled one. Nothing changes unless you ask: with no configuration, or with `include_extensions=false`, queries see only the bundled X3D Ontology.

```bash
# files and/or directories of .ttl, separated by the OS path separator
export X3D_MCP_EXTRA_ONTOLOGIES=/path/to/3D_perspective_skill/ontology
```

Extensions that ground their concepts in X3D Ontology **4.1** are rewritten to the bundled **4.0** namespace as they load, so a query can join them to bundled classes. Terms that exist only in 4.1 have no 4.0 class; they are listed by `X3DOntology.extension_status()["unresolved_x3d_terms"]`. Example (spatial relations grounded in X3D nodes):

```sparql
SELECT ?concept ?node WHERE { ?concept sc:x3dNode ?node }
```

### Semantic Web Tools

A scene as RDF, checked with SPARQL and SHACL next to the XML validators. The ontology proposes, the shapes dispose, the validators gate. See [docs/semantic-web-tools.md](docs/semantic-web-tools.md).

| Tool | Description |
|------|-------------|
| `scene_to_rdf` | X3D to Turtle by the conventions of the Consortium's `X3dToTurtle.xslt` (DEF-named individuals, `has<containerField>` links with DTD defaults, rdf:Lists for vectors and colours), in Python. The graph is kept for the session under a `graph_id`. |
| `sparql_scene` | SELECT/ASK over a scene graph joined with the X3D Ontology 4.1 (or 4.0). Same guard as `query_ontology` (no UPDATE, SERVICE or FROM), deadline, row cap, stable pages. |
| `shacl_validate` | The bundled `x3d-core` SHACL shapes: colour and scalar ranges, SFColor arity, Shape geometry, USE type and target, Viewpoint, ROUTE endpoints, field domains, children types, unique DEF. Each result has a `check_id` and a `fix_hint`; `extra_shapes_ttl` adds your own. |
| `rdf_infer` | What reasoning adds, per node: subclass types by default; the RDFS / OWL-RL closure with a per-node type count and an explanation of it. |
| `ontology_vs_gate` | Where a node may go, three ways: the ontology's `node_parents`, the X3DUOM's `where_can_place`, the XSD; with the counting rules. |

Every answer carries `instrument` (commit, ontology / shapes / X3DUOM sha256, rdflib and pyshacl versions) for `claim_append`.

### Brief Tools

A scene described in a size you set, without the scene's own words. See [docs/scene-brief.md](docs/scene-brief.md).

| Tool | Description |
|------|-------------|
| `scene_brief` | A trust-tiered description of a scene within a hard `budget_bytes` cap: node census, the authored pose's bounding box, first viewpoint, lights, materials, ROUTE counts, and the XSD and semantic verdicts as structure (never their messages). Text the author wrote (DEF names, `meta`, titles, descriptions, urls, Script source, comments) is counted and digested under `untrusted`, and quoted there only on request. Read-only; `return_mode` full, summary or blob. |

### Evidence Tools

The quote behind a value, checked by code. A writer lists, per value, the exact words it read the value from; the tool finds the quote in its source, compares the value with it, and binds the value to the scene's own attribute. Verdicts `verified`, `reworded`, `check`, `unchecked`. No model is called. See [docs/scene-evidence.md](docs/scene-evidence.md).

| Tool | Description |
|------|-------------|
| `scene_evidence` | Claims `{field, value, quote, source}` against the sources they cite and against the scene: FIND (is the quote there), COMPARE (is the value in it, with unit, colour-name and number-word readings accepted only when the quote itself carries the evidence), BIND (does the scene hold the value). Items carry verdicts, offsets, line and column and the `n<k>` handles of `scene_brief`; a quote or value is never repeated unless `text="quoted"`. `expect="inventory"` adds coverage over the scene's value-bearing attributes. Read-only; `return_mode` full, summary or blob. |

### Render Tools

| Tool | Description |
|------|-------------|
| `x3dom_page` | Wrap X3D content (full document or scene fragment) in a standalone X3DOM HTML page for browser viewing. Lowercases tag/attr names, strips namespace declarations, embeds X3DOM 1.8.2 from CDN. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). |
| `x3dom_starter` | Return a starter X3DOM HTML page with a small example scene. Useful as a known-good baseline. |
| `render_image` | Render a scene to PNG via a headless X\_ITE browser (Playwright/Chromium), covering PBR materials and HAnim that X3DOM leaves blank headlessly. Requires the optional `[render]` extra. |
| `render_aovs` | Render one view to vision passes with [x3d.wgpu](https://github.com/hagopjay/x3d.wgpu): RGB, instance ids (DEF, node type and PROTO per id), planar metric depth, world normals and a pinhole `camera.json` (K, OpenCV and OpenGL extrinsics). Re-checks the manifest's sha256 for every file. Needs the `x3d-view` binary: set `X3D_VIEW_BIN` or put it on PATH. |
| `ifc_ids_check` | Check an IFC model against a buildingSMART IDS with IfcOpenShell's ifctester: per specification, elements applicable, passed and failed, each failure's GlobalId, class, Name and reason. A specification that applies to nothing is reported as `vacuous`, not as a pass, and a malformed IDS as `ids-invalid`. Needs the optional `[ifc]` extra. |
| `render_current_scene` | Render the current granular scene to PNG via the same X\_ITE backend. |

### Scene Manipulation Tools

Operate on serialized X3D content (file path or inline XML) and return the modified document. Distinct from the granular tools, which mutate the in-memory `SceneManager` state.

| Tool | Description |
|------|-------------|
| `modify_x3d_node` | Update one or more attribute values on a DEF'd node. Field changes passed as a JSON object string. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). |
| `remove_x3d_node` | Remove a node and its children. Identify by DEF name or by node type plus index. |
| `move_x3d_node` | Reparent a DEF'd node. Empty `new_parent_def` moves it to the Scene root. Rejects moves that would create a cycle. |

### Blob Tools

For documents too large to pass through the model (a 10 MB scene, a splat file). Store the bytes once, then name them with `blob_id` on `validate_x3d`, `validate_semantic`, `autofix_x3d`, `repair_x3d`, `convert_x3d` and the three scene manipulation tools; add `return_mode="summary"` or `"blob"` to get a digest or a new id back instead of the document. On by default under stdio; over HTTP only when `X3D_MCP_BLOB_TOKEN` is set. See [docs/transfer-layer.md](docs/transfer-layer.md).

| Tool | Description |
|------|-------------|
| `blob_put` | Store a small document (text, or base64 with an optional gzip/br/zstd stream) and return its `blob_id`, the SHA-256 of the content. Larger files go to `PUT /blob` over HTTP, or `path=` under stdio. |
| `blob_info` | Size, stored size, media type, expiry and a text preview of a stored blob. |
| `blob_read` | A window of a blob's bytes, paged with `offset` / `length`. |
| `blob_delete` | Drop a blob now (blobs also expire on their own). |

### Splat Tools

Gaussian splat files are 5 to 65 MB and one `GaussianSplats` node cannot be validated past roughly 75,000 to 100,000 splats, fewer with spherical harmonics (libxml2's 10 MB start-tag limit), so they are read on the server and never pass through the model. Both tools take `path` (stdio only) or `blob_id`; they need numpy (`pip install 'x3d-mcp[splat]'`) and are not registered without it. See [docs/splats.md](docs/splats.md).

| Tool | Description |
|------|-------------|
| `splat_inspect` | Report on an SPZ (v2, v3, v4), a binary 3DGS PLY or an X3D text scene: count, SH degree, bounding box, statistics, memory estimates, how many chunks X3D validation needs, and an ok / suspect / unusable verdict with a reason per finding. About half a second for 500,000 splats; builds no XML. |
| `splat_chunk` | Cut the cloud into compact spatial chunks and write an envelope: `scene.x3d` (Inline nodes), `chunks/cNNN.x3d` (each valid, under 8 MB of start tag) and `manifest.json` with sha256 digests. Files go to the blob store (a file's blob id is its sha256) or, under stdio, to `out_dir`. The answer lists ids and sizes, never contents. |

`validate_x3d` on a scene that is still too big answers `verdict: "not-checkable-at-this-size"` with an array-level check and a structure check, instead of `XML parse error`.

### Geo-BIM Tools (CesiumJS / 3D Tiles and IFC)

X3D says where a model is with `GeoLocation`; 3D Tiles says it with a root `transform`; IFC says what each part is. These tools keep the three in step. Standard library only, always registered. See [docs/geo-bim.md](docs/geo-bim.md) and the receipted demo, x3d.demo `docs/demos/geo-bim/v1/`.

| Tool | Description |
|------|-------------|
| `geo_place_x3d` | Wrap a scene in `GeoLocation` (`"GD" "WE"`, height above the WGS84 ellipsoid), add `component Geospatial 1`; refuses out-of-range (swapped) coordinates and a second placement. |
| `tileset_from_geo_x3d` | A geo-placed X3D + its glb -> a 3D Tiles 1.1 `tileset.json`: root = east-north-up at the geoCoords (the matrix CesiumJS `eastNorthUpToFixedFrame` returns), box from the glb's own vertices in the Z-up tile frame. |
| `ifc_features_glb` | A glb from x3d.loom ifc2x3d + x3d-blender-io -> `EXT_mesh_features` + `EXT_structural_metadata`: every IfcProduct a feature with GlobalId, class, name, storey, status, surface, role, pset, so CesiumJS picks, styles and hides by them. Transforms baked, triangles kept one for one. |
| `tileset_inspect` | What 3d-tiles-validator cannot see: where the root frame sits on Earth and whether it is ENU there, content outside its tile's box (with a hint when the box was written Y-up), b3dm 8-byte alignment, feature-table counts and properties. |

### Animation Tools

Generate event-driven animation in X3D content (TimeSensor + Interpolator + ROUTE chains). Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp).

| Tool | Description |
|------|-------------|
| `animate_x3d_node` | Insert a complete animation chain for a target field. Auto-selects the interpolator from the field's type via X3DUOM (SFRotation -> OrientationInterpolator, SFVec3f -> PositionInterpolator, SFColor -> ColorInterpolator, SFFloat -> ScalarInterpolator, etc.). |
| `add_x3d_route` | Validate and insert a single ROUTE statement, with full DEF / field / accessType / type-match checking. |
| `x3d_animation_info` | Reference documentation for X3D's animation system. Topics: `interpolators`, `timesensor`, `routes`, `examples`, or empty for overview. |

## MCP Prompts

Guided multi-step workflows. Prompts steer the LLM through the right tool sequence for tasks where ordering matters. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp).

| Prompt | Argument | Description |
|--------|----------|-------------|
| `build_scene` | `description` | Step-by-step guide to build an X3D scene from scratch. Covers both workflow and granular paths, validation, and X3DOM rendering. |
| `audit_scene` | `content` | Audit existing X3D content for schema and authoring issues. Walks through `validate_x3d`, `validate_semantic`, `describe_node`, and the scene CRUD tools. |
| `semantic_audit` | `content`, `focus` | Audit what a scene means: `scene_to_rdf`, `sparql_scene`, `shacl_validate`, then `validate_x3d` / `validate_semantic`, with each verified finding recorded by `claim_append`. |
| `animate_scene` | `target_description` | Add animation. Walks through `x3d_animation_info`, `describe_node`, `animate_x3d_node`, validation, and rendering. |
| `convert_to_x3dom` | -- | Convert X3D content to a browser-viewable X3DOM HTML page via `validate_x3d` and `x3dom_page`. |

## Dataset Pipeline

Tools for building, normalizing, augmenting, and generating X3D training data for fine-tuning.

### Schema Normalization

Normalize mixed-type metadata fields to a consistent schema:

```bash
python -m dataset.normalize input.jsonl output.jsonl --report
python -m dataset.validate_schema input.jsonl
```

### Augmentation

Tunable augmentation with configurable instruction diversity, X3D mutation, and token budget:

```bash
python -m dataset.augment base.jsonl augmented.jsonl \
    --ratio 5 --seed 42 \
    --instruction-diversity 0.5 \
    --x3d-mutation 0.3 \
    --max-tokens 8192
```

### Filtering

Filter by source (original/augmented) and token budget:

```bash
python -m dataset.filter input.jsonl output.jsonl --source original --max-tokens 8192
```

### Numeric Sequence Generation

Generate training examples targeting long numeric arrays (IndexedFaceSet, Extrusion, Interpolator):

```bash
python -m dataset.generate output.jsonl \
    --type all --count 50 --complexity mixed \
    --validate --seed 42
```

## X3D Standard Reference

This server targets **X3D version 4.1** (candidate draft, building on ISO/IEC 19775-1:2023 v4.0).

### Supported Encodings

| Encoding | Extension | Spec |
|----------|-----------|------|
| XML | `.x3d` | ISO/IEC 19776-1 |
| JSON | `.x3dj` | ISO/IEC 19776-5 |
| ClassicVRML | `.x3dv` | ISO/IEC 19776-2 |

### Profiles

Default profile is `Interchange` (static geometry, textures, lighting, navigation). Automatically upgraded to `Immersive` or `Full` when the scene uses sensors, animation, scripting, or advanced components.

| Profile | Use Case |
|---------|----------|
| Core | Minimal baseline |
| Interchange | Asset sharing, static 3D models |
| Interactive | User interaction, basic behaviors |
| Immersive | Sensors, animation, scripting, physics |
| Full | Everything |
| CADInterchange | Engineering / product design |

### Key Components (37 total)

Geometry3D, Shape, Grouping, Rendering, Lighting, Texturing, Navigation, EnvironmentalEffects, Interpolation, PointingDeviceSensor, EnvironmentalSensor, KeyDeviceSensor, EventUtilities, Sound, Text, Scripting, Shaders, NURBS, Geospatial, HAnim, CADGeometry, RigidBodyPhysics, ParticleSystems, VolumeRendering, Followers, Picking, Layering, Layout, Texturing3D, CubeMapTexturing, TextureProjection, Annotation, DIS, Core, Time, Networking, Geometry2D.

Full node reference: [docs/x3d-node-reference.md](docs/x3d-node-reference.md)

## Dependencies

| Package | Version | Purpose |
|---------|---------|---------|
| `mcp` | >=1.7,<2 | MCP SDK (FastMCP). The 2.x SDK renamed FastMCP to MCPServer and moved the import path, so the server does not start on it |
| `x3d` | >=4.0.65.5,<5 | Official X3D scene construction and type validation |
| `lxml` | >=6.0 | XSD validation, Schematron validation, XSLT transforms |
| `xmlschema` | >=4.3 | Pure-Python XSD validation (fallback) |
| `jsonschema` | >=4.26 | JSON Schema validation for X3D JSON encoding |
| `rdflib` | >=7.0 | SPARQL queries over the bundled X3D Ontology and scene graphs |
| `pyshacl` | >=0.30,<1 | `shacl_validate`; its `owlrl` dependency runs the `rdfs` / `owl-rl` profiles of `rdf_infer` |
| `numpy`, `zstandard` | >=1.26, >=0.23 (optional `[splat]` extra) | Reading SPZ and PLY splat files (`splat_inspect`, `splat_chunk`); `zstandard` is for SPZ version 4 |
| `playwright` | >=1.40 (optional `[render]` extra) | Headless Chromium for `render_image` / `render_current_scene` |
| X\_ITE | 16.4.3, pinned, loaded from jsDelivr at render time | WebGL engine behind `render_image`; set `X3D_MCP_XITE_JS` to a locally served `x_ite.min.js` for offline use (see Rendering offline) |
| `x3d-view` | from x3d.wgpu, `cargo build --release` (optional) | Renderer behind `render_aovs`; runs headless on Vulkan, Metal, DX12 or Mesa lavapipe |

### Rendering offline

`render_image` loads X\_ITE from jsDelivr, pinned to one version so renders do not change under a running server. X\_ITE fetches its component modules lazily relative to that script URL, so on a host without internet access serve the package locally and point the server at it:

```bash
npm install x_ite@16.4.3
npx serve node_modules/x_ite/dist          # serves x_ite.min.js and assets/
export X3D_MCP_XITE_JS=http://127.0.0.1:3000/x_ite.min.js
```

Any URL that serves `x_ite.min.js` with its `assets/` directory beside it works, including a path on the same server.

## Docker

Two images:

- **`Dockerfile`** -- production server image. Runs the Streamable HTTP transport by default (`MCP_TRANSPORT=streamable-http`, port from `PORT`), making the repo deploy-ready for hosts that auto-detect a root Dockerfile (Render, Fly.io, Railway, Cloud Run, etc.).
- **`Dockerfile.test`** -- CI/pytest image, used by docker-compose:

```bash
docker compose up --build
```

The test container mounts `src/` and `tests/` from the host. Logs are written to `output/logs/`.

## Reference Documentation

| Document | Description |
|----------|-------------|
| [docs/x3d-standard-overview.md](docs/x3d-standard-overview.md) | ISO standards, scene graph architecture, profiles, components, field types, execution model |
| [docs/x3d-file-structure.md](docs/x3d-file-structure.md) | Minimal valid files (XML/JSON/VRML), DOCTYPE declarations, encoding rules, 4-layer validation |
| [docs/x3d-node-reference.md](docs/x3d-node-reference.md) | All ~260 nodes organized by component with descriptions |
| [docs/x3d-examples.md](docs/x3d-examples.md) | Code patterns from hello world through PBR and animation. Links to 4,142+ Web3D example scenes |
| [docs/x3d-tools-and-references.md](docs/x3d-tools-and-references.md) | URLs for schemas, DTDs, X3DUOM, validators, viewers, converters, libraries |
| [docs/x3d-validation-strategy.md](docs/x3d-validation-strategy.md) | Validation approach: X3DUOM parsing, XSD, Schematron, containerField rules |
| [docs/ecosystem-research.md](docs/ecosystem-research.md) | Survey of existing tools, Python vs TypeScript analysis, community resources |
| [docs/transfer-layer.md](docs/transfer-layer.md) | Large scenes: the blob store, `/blob` upload routes, `blob_id` / `return_mode` on the tools, operator settings |
| [docs/semantic-web-tools.md](docs/semantic-web-tools.md) | Scenes as RDF: `scene_to_rdf` conventions and fidelity, `sparql_scene`, the `x3d-core` SHACL shapes, `rdf_infer`, `ontology_vs_gate`, `instrument`, limits |
| [docs/scene-brief.md](docs/scene-brief.md) | `scene_brief`: a budgeted, trust-tiered scene description; the facets, the budget ladder, what is kept out and why, limits, what was measured |
| [docs/scene-evidence.md](docs/scene-evidence.md) | `scene_evidence`: the quote behind a value, checked by code; the verdicts, the field forms, what is kept out, limits, what was measured |
| [docs/splats.md](docs/splats.md) | Gaussian splats: `splat_inspect`, `splat_chunk`, the chunked envelope, the oversize verdict of `validate_x3d`, limits, what was and was not verified |

## External References

- X3D Specification (v4.1 draft): https://www.web3d.org/specifications/X3Dv4Draft/ISO-IEC19775-1v4.1-CD/Part01/Architecture.html
- X3D Specification (v4.0): https://www.web3d.org/specifications/X3Dv4Draft/ISO-IEC19775-1v4-WD2/Part01/Architecture.html
- X3D Tooltips (HTML): https://www.web3d.org/x3d/tooltips/X3dTooltips.html
- X3D Tooltips Profile (XML): https://www.web3d.org/x3d/tooltips/x3d-4.0.profile.xml
- X3D Examples Archive: https://www.web3d.org/x3d/content/examples/X3dForAdvancedModeling/
- X3D Resources: https://www.web3d.org/x3d/content/examples/X3dResources.html
- X3D Schemas and DTDs: https://www.web3d.org/specifications/
- X3D Unified Object Model: https://www.web3d.org/specifications/X3DUOM.html
- X3D Schematron QA: https://www.web3d.org/x3d/tools/schematron/X3dSchematron.html
- X3D JSON Encoding (19776-5): https://www.web3d.org/documents/specifications/19776-5/V3.3/Part05/concepts.html
- x3d.py Python Package: https://www.web3d.org/x3d/stylesheets/python/python.html
- MCP Specification: https://modelcontextprotocol.io/specification/2025-11-25
- FastMCP Documentation: https://gofastmcp.com/servers/tools
- Web3D Consortium: https://www.web3d.org

## Acknowledgments

The following features were adopted based on guidance from **Nikhil Narra** ([@niknarra](https://github.com/niknarra)), **Nicholas Polys** ([@npolys](https://github.com/npolys)), and **Don Brutzman** ([@brutzman](https://github.com/brutzman)) of the Web3D Consortium and X3D AI Working Group:

- **Semantic validation** (Validation Tools, Layer 4 of the pipeline) -- DEF/USE consistency, ROUTE validity, Shape completeness, empty-group detection, missing-Viewpoint advisory
- **Animation tools** -- TimeSensor + Interpolator + ROUTE chain auto-generation, single ROUTE insertion with type checking, animation reference docs
- **X3DOM rendering** -- standalone HTML page wrapper for browser preview
- **Scene CRUD** -- modify/remove/move operations on serialized X3D content with cycle detection
- **MCP guided prompts** -- `build_scene`, `audit_scene`, `animate_scene`, `convert_to_x3dom`

Reference implementation: [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). Related published work:

- Nikhil Narra, Anuj Marisetty, Nicholas Polys, and Ben Sandbrook. **X3Test: A Headless Browser-Based Framework for Automated Performance Benchmarking of X3D/X3DOM Scenes.** *Proceedings of the 30th International Conference on 3D Web Technology (Web3D '25)*, Siena, Italy, September 9-10, 2025. ACM, ISBN 979-8-4007-2038-3. [doi:10.1145/3746237.3746315](https://doi.org/10.1145/3746237.3746315) -- 3rd place, Web3D 2025 Tools Competition. Repo: [VT-Visionarium/X3Test](https://github.com/VT-Visionarium/X3Test). VTechworks copy: [471dddd8](https://vtechworks.lib.vt.edu/items/471dddd8-7665-4e6f-a8f5-7f9276213835).
- Earlier work probing visual/spatial knowledge in LLMs: [doi:10.1145/3665318.3677159](https://doi.org/10.1145/3665318.3677159), with the [LLM-generated X3D Model Browser](https://metagrid1.sv.vt.edu/~bsandbro/x3dgen/all_models/) as an empirical artifact.

Coordination ongoing via the X3D AI Working Group ([ai@web3d.org](https://web3d.org/mailman/listinfo/ai_web3d.org)) and the Web3D Consortium.

## License

[Web3D Consortium Open-Source License](https://www.web3d.org/license) -- see [LICENSE](LICENSE).
