# x3d_mcp

Build, check, animate and preview [X3D scenes](https://www.web3d.org/x3d/what-x3d) from a [Model Context Protocol (MCP)](https://en.wikipedia.org/wiki/Model_Context_Protocol) client. The server exposes **70 core tools**, **four guided prompts**, **two ontologies** and a **searchable Example Archives index**. It runs locally over stdio or serves clients over Streamable HTTP.

[Quickstart](#quickstart) · [Detailed start](#detailed-start) · [Client configuration](#client-configuration) · [Validation](#validation-pipeline) · [Tools](#mcp-tools) · [Tests](#testing-and-evaluation) · [Self-hosting](DEPLOYMENT.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

## Overview

An MCP client translates a request such as “make a red sphere” into structured tool arguments. The Python server builds X3D, checks documents against bundled standards data and returns XML, JSON or ClassicVRML. You can work with a complete document or edit a scene node by node in one client session.

[Extensible 3D (X3D) Graphics](https://www.web3d.org/x3d/what-x3d) is an open, royalty-free international standard for publishing, viewing, printing and archiving interactive 3D models. It also supports Humanoid Animation (HAnim) for articulated skeletons and skin.

Our paper 
*[x3d_mcp: A Model Context Protocol Server for AI-Assisted X3D Authoring](docs/Model_Context_Protocol__MCP__for_Machine_Aided_X3D_Authoring.3822516.3834882.pdf)* 
by Nikhil Narra, Rick Lentz, Nicholas Polys, and Don Brutzman
describes project motivation and details, presented at the [Web3D 2026 Conference](https://web3d.siggraph.org/2026) (13-15 October 2026, Doha Qatar).

- This paper is available in the [ACM Digital Library](https://dl.acm.org/doi/10.1145/3822516.3834882)
- Also available: [presentation slideset](docs/Presentation_x3d_mcp_Web3D2026.pdf)
- This paper was presented with
[Web3D 2026 Conference Award for Scientific Excellence](docs/BestPaperAwardWeb3d2026.pdf)
as noted in the [Web3D 22026 Awards Presentation](docs/Web3D2026AwardsCeremony.pdf).
- TODO, when released: presentation video
- [Demonstration video](docs/X3D_MCP_DemoWeb3D2026.mp4) - TODO put on Web3D Consortium YouTube

Comments are always welcome!

This project supports the [AI with X3D Special Interest Group](https://www.web3d.org/working-groups/ai-x3d) of the [Web3D Consortium](https://www.web3d.org). 
It integrates prior work from [ricklentz/x3d_mcp](https://github.com/ricklentz/x3d_mcp) and [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). 

For mcp protocol background, see the 
[MCP introduction](https://modelcontextprotocol.io/docs/2026-07-28/getting-started/intro) and 
[Linux Foundation Projects](https://lfprojects.org).

## Quickstart

TODO:  provide incantations for someone to quickly get up and running with Claude or another LLM.  See [#issue 47](https://github.com/Web3DConsortium/x3d_mcp/issues/47)

## Detailed start
Use Python 3.12 or later, Git and [uv](https://docs.astral.sh/uv). From a terminal, clone the repository and run the server.

```bash
git clone https://github.com/Web3DConsortium/x3d_mcp.git
cd x3d_mcp
uv sync
uv run x3d-mcp
```

**The default stdio server waits for an MCP client.** A quiet terminal is expected. Press Ctrl+C to stop the manual launch, then [configure your client](#client-configuration) to start its own process.

### Try a scene

In the client, call `create_geometry` with these arguments.

```json
{
  "shape": "sphere",
  "size": [1.5],
  "color": [0.9, 0.1, 0.1],
  "encoding": "xml"
}
```

1. Pass the returned XML as `content` to `validate_x3d` and `validate_semantic`. The first checks the XML schema. The second reports authoring issues, such as the absence of a viewpoint.
2. Pass the same XML to `x3dom_page` and save the returned HTML to preview it in a browser. For a PNG, [enable local rendering](#optional-png-rendering).
3. Try [a table with several objects](examples/02_composed_table.md) or explore the [solar system example](examples/solar_system_x3dom.html).

### Install a local wheel

From the checkout, build the wheel and install it into a separate Python environment. The commands below use a POSIX shell.

```bash
uv build --wheel
uv venv --python 3.12 .venv-wheel
uv pip install --python .venv-wheel/bin/python dist/x3d_mcp-*.whl
.venv-wheel/bin/x3d-mcp
```

In the activated environment, `x3d-mcp` and `python -m x3d_mcp` both start the server. Point a client at the absolute path to the installed executable to use it outside the checkout. Existing configurations that launch `uv run python src/server.py` from the repository still work.

### Optional PNG rendering

For trusted scenes in a local stdio session, install the `render` extra and the browser used by [Playwright](https://playwright.dev/python/docs/browsers).

```bash
uv run --extra render python -m playwright install chromium
uv run --extra render x3d-mcp
```

For clients using `uv run`, include `"--extra", "render"` before `"x3d-mcp"` in the argument list. PNG rendering loads X_ITE 16.9.1 from a CDN. The HTML preview loads X3DOM 1.8.2 from a CDN. Both viewers may load resources referenced by the scene.

### Optional model documentation and Schematron

For trusted scenes over local stdio, install the `xslt` extra and configure a pinned Web3D stylesheet for each tool you need. Both tools check the file digest before running a local SaxonC worker. Neither stylesheet is bundled.

- [Model documentation](docs/model-documentation.md) uses `X3D_DOCUMENTATION_XSLT`. Save the HTML returned by `document_x3d` to browse the source and event routing table.
- [Schematron validation](docs/schematron.md) uses `X3D_SCHEMATRON_XSLT`. Call `validate_schematron` explicitly for additional diagnostics. Allow several GiB of memory and roughly a minute for compilation, depending on the machine.

### Optional talking heads

`speak_x3d` turns a sentence into a glass HAnim head that says it, on its own or inside a copy of a world you already have. It runs [Glassvoice](https://github.com/nicholaslocascio/glassvoice), a simulated vocal tract, on your machine. Set `GLASSVOICE_DIR` and see [talking heads](docs/speech.md).

### Streamable HTTP transport

This repository provides a self-hosted server. It does not advertise a public Web3D endpoint. To start a private endpoint on this machine, bind to the loopback address.

```bash
MCP_TRANSPORT=streamable-http HOST=127.0.0.1 PORT=8000 uv run x3d-mcp
```

Connect a Streamable HTTP client to `http://127.0.0.1:8000/mcp`. In another terminal, `curl http://127.0.0.1:8000/pulse` should return `{"status":"ok"}`. The root path `/` returns server information. The same endpoints are available in the [Docker image](#docker).

**Keep HTTP private or use an authenticated gateway.** The server has no built-in authentication. When `MCP_TRANSPORT` is `streamable-http` or `http`, the default `HOST` is `0.0.0.0` and the default `PORT` is `8000`.

| Capability | Local stdio | Streamable HTTP |
|---|---|---|
| Granular scene | In memory for the session | Separate in-memory scene per session |
| Document input | Inline text or a local file for tools that support paths | Inline text only |
| Interactive HTML | `x3dom_page` and `x3dom_starter` | Same, rendered in the client’s browser |
| PNG rendering | `render_image` and `render_current_scene` with the `render` extra | Disabled, including `save_path` |
| Model documentation and Schematron | Optional `xslt` extra and local stylesheets | Disabled |
| Talking heads | `speak_x3d` with Node and `GLASSVOICE_DIR` | Disabled |

On disconnect, MCP SDK 1.30.0 can log `ClosedResourceError` from the standalone SSE writer after a successful `DELETE /mcp`. In the [HTTP check](ci/check_http.py), the other client retains its scene and a new session starts empty. Investigate errors during active requests separately.

### MCP Inspector

With Node.js and `npx` available, launch the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector) from the checkout.

```bash
npx @modelcontextprotocol/inspector uv run x3d-mcp
```

Connect over stdio and try `list_profiles` or the [sphere example](#try-a-scene). To inspect a running HTTP server, launch `npx @modelcontextprotocol/inspector` and select Streamable HTTP with the `/mcp` URL above.

## Client Configuration

Replace `/absolute/path/to/x3d_mcp` with the checkout path. If your client cannot find `uv`, use its absolute path as the command. Keep each argument separate even when the path contains spaces.

### Claude Desktop

Merge the `x3d` entry into `mcpServers` in [Claude Desktop’s configuration](https://modelcontextprotocol.io/docs/develop/connect-local-servers) and restart the app.

- **macOS** — `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows** — `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "x3d": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/x3d_mcp", "x3d-mcp"]
    }
  }
}
```

### Claude Code

Register a [user-scoped server](https://code.claude.com/docs/en/mcp) across projects.

```bash
claude mcp add --scope user --transport stdio x3d -- uv run --directory "/absolute/path/to/x3d_mcp" x3d-mcp
```

### Cursor

Use the [same JSON configuration](#claude-desktop) in [`.cursor/mcp.json`](https://cursor.com/docs/context/mcp) at your project root.

### Other MCP Clients

Clients that accept a single stdio command can launch the server directly.

```bash
uv run --directory "/absolute/path/to/x3d_mcp" x3d-mcp
```

## Design Decisions

### Two Operating Modes

| Goal | Tool sequence | Where the scene lives |
|---|---|---|
| Generate a document | `create_geometry` for one primitive or `compose_scene` for several | The returned document. Pass it to document tools as `content`. |
| Build a scene incrementally | `reset_scene`, `create_node`, `set_field`, `add_child`, `get_scene` | The current MCP session. Save the result of `get_scene` before disconnecting. |

Workflow tools and XML editing tools return documents independently of the granular session. For an existing file, start with the `audit_scene` prompt. For a new scene, use `build_scene`.

### Validation Pipeline

The checks depend on the path into the server. The four levels below match the [evaluation harness](evaluation/ablation_matrix.py).

1. **Type checking at generation time** -- `x3d.py` enforces field types, ranges, and enumerations during scene construction
2. **XSD validation** -- `lxml.etree.XMLSchema` against the bundled schema matching the document's `version` attribute: `x3d-4.0.xsd` for 4.0 (ratified), `x3d-4.1.xsd` for 4.1 (draft) and for documents with no version. X3D 3.x documents are checked against 4.0 (a superset of 3.3). When validation fails because a node exists only in a later version, the result's `notes` name the node and the version that has it (e.g. "EnvironmentLight ... added in X3D 4.1").
3. **JSON Schema validation** -- `jsonschema.Draft202012Validator` against `x3d-4.0-JSONSchema.json` (Web3D Consortium, 364 `$defs`). Catches misspelled keys (`head`/`meta`/etc.), unknown node names inside `Scene`, missing required fields (`encoding`, `@version`, `@profile`, `Scene`), and wrong-type values. Web3D has not yet published a 4.1 JSON Schema, so the 4.0 schema is bundled in the meantime.
4. **Semantic checks** -- imperative Python checks for authoring-level bugs XSD cannot express: nodes outside the declared profile and `<component>` statements (ISO/IEC 19775-1 clause 7.2.5; membership comes from the X3DUOM profile and componentInfo data, and the report lists the component statements that would fix it), missing geometry/appearance on Shapes, empty grouping nodes, duplicate DEFs, USE/DEF consistency (a DEF named by a ROUTE, IMPORT or EXPORT counts as used) and USE-before-DEF ordering, wrong or defaulted containerField (with the canonical field suggested), more than one node filed in an SFNode field (two Material nodes in one Appearance pass the XSD; the X3DUOM field type decides), ROUTE field/access-type/type validity (honoring Script and ProtoInstance declared interfaces and the spec's set_X/X_changed aliases), interpolator key/keyValue length mismatches, naming conventions (periods and hyphens in DEF/USE/name values), and missing Viewpoints. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp) (Nikhil Narra, Nicholas Polys -- Virginia Tech / Web3D Consortium).

For a JSON document, call `validate_x3d` with `encoding="json"`. The bundled experimental X3D 4.0 JSON Schema provides a separate validation path.

- **Compatibility mode** (default) accepts the 4.1 version label and reads `NavigationInfo.type` as the MFString array the X3DUOM defines, as in the [Web3D LOD example](https://www.web3d.org/x3d/content/examples/X3dForWebAuthors/Chapter03Grouping/LODExample.json). The report adds a `warning` when either exception applies.
- **Strict mode** applies the bundled 4.0 schema exactly as published. Set `strict_json` to `true` in the tool arguments.

Semantic checks also cover malformed HTTP URLs and URL fallback order. They build on [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp) by Nikhil Narra and Nicholas Polys of Virginia Tech and the Web3D Consortium.

### X3DUOM as Foundation

The bundled X3D Unified Object Model (X3DUOM) 4.1 describes 267 concrete nodes across 37 components. The server loads it at runtime for field types, defaults, ranges, access, inheritance and child placement. `describe_node` supplements these definitions with hints and warnings from the 4.0 tooltip profile. The [ontology tools](#semantic-query-tools) use a separate RDF graph.

## Architecture

The wheel installs the server under `x3d_mcp`. The dataset, evaluation and test commands run from a source checkout.

| Location | Responsibility |
|---|---|
| [`src/x3d_mcp/server.py`](src/x3d_mcp/server.py) | FastMCP registration, transport selection and health routes. [`__main__.py`](src/x3d_mcp/__main__.py) and the [checkout launcher](src/server.py) call the same entry point. |
| [`tools/`](src/x3d_mcp/tools) | Workflow and granular authoring, XML editing, animation, validation, queries, rendering and prompts |
| [`x3d_utils/`](src/x3d_mcp/x3d_utils) | Scene graph, typed encoding, input handling, X3DUOM, tooltips and ontology loading |
| [`validation/`](src/x3d_mcp/validation) | XML and JSON validation, semantic diagnostics and `containerField` repair |
| [`validation/schemas/`](src/x3d_mcp/validation/schemas) | Bundled schemas, DTDs, object models, tooltip profile, JSON schema and Turtle ontologies |
| [`data/`](src/x3d_mcp/data) | Compressed archive metadata, source fingerprints and exclusions |
| [`tests/`](tests) and [`ci/`](ci) | Regression tests, dependency constraints, installed-wheel checks and Web3D source pins |
| [`evaluation/`](evaluation) | Validation coverage, ontology comparisons and mesh scans |
| [`dataset/`](dataset) | Command-line utilities for preparing training data |
| [`mcp_compat.py`](src/x3d_mcp/mcp_compat.py) | The one import point for the MCP SDK; runs on mcp 1.x and 2.x |
| [`transfer/`](src/x3d_mcp/transfer) | Blob store and routes; SPZ and PLY readers, splat chunker and inspector |
| [`mujoco_bridge/`](src/x3d_mcp/mujoco_bridge) | X3D to MuJoCo bridge |
| [`usd/`](src/x3d_mcp/usd) | X3D to OpenUSD SimReady and back |

Module guide. Every path below is under `src/x3d_mcp/` (the old top-level `tools/`, `validation/`, `x3d_utils/`, `transfer/` and `mcp_compat.py` moved there).

<details><summary>File-by-file listing</summary>

```
x3d_mcp/                  # src/x3d_mcp/
    server.py              # FastMCP server, tool registration (src/server.py is a launcher)
    tools/
      workflow.py          # High-level scene generation tools
      granular.py          # Low-level node manipulation tools
      validate_tool.py     # Validation MCP tool wrappers
      convert.py           # Encoding conversion (XML, JSON, VRML)
      query.py             # Node/field metadata queries
      render.py            # X3DOM HTML pages + X_ITE render-to-PNG (optional playwright)
      scene_ops.py         # Scene CRUD: modify, remove, move nodes
      speech.py            # speak_x3d: a sentence to a talking head (optional Node + Glassvoice)
      animate.py           # Animation chain generation (TimeSensor + Interpolator + ROUTE)
      semantics.py         # SPARQL query tools over the bundled X3D Ontology
      semantic_web.py      # scene_to_rdf, sparql_scene, shacl_validate, rdf_infer, ontology_vs_gate
      scene_brief.py       # scene_brief (a thin wrapper over x3d_utils/scene_brief.py)
      scene_evidence.py    # scene_evidence (a thin wrapper over x3d_utils/scene_evidence.py)
      splats.py            # splat_inspect, splat_chunk (optional numpy)
      usd_simready.py      # x3d_to_usd, usd_to_x3d, usd_round_trip, simready_check (optional usd-core), simready_annotate_x3d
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
    usd/                   # X3D <-> OpenUSD SimReady: a reader and a writer per format around one model (model.py), comparison, NVIDIA's verdict, drop test, command line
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

</details>

The bundled schemas, DTDs, X3DUOM, tooltip profile, JSON schema and ontologies are copies of the files published at [web3d.org](https://www.web3d.org/specifications/), which are authoritative. The XML Signature schema that the X3D schemas import comes from the W3C. [`ci/web3d_sources.json`](ci/web3d_sources.json) records each file's source and SHA-256, and the test suite checks the bundled bytes against it. Builds and tests never download these files. A [weekly workflow](.github/workflows/web3d-sources.yml) compares the copies with web3d.org and opens a pull request with test results when anything changes. See [updating bundled Web3D files](CONTRIBUTING.md#updating-bundled-web3d-files).

## MCP Tools

### Workflow Tools

Each call returns a new X3D document. Set `encoding` to `xml` (default), `json` or `vrml`.

| Tool | Description |
|---|---|
| `create_scene` | Create an empty scene using `description` as the title. Accepts an optional `profile`. |
| `create_geometry` | Generate one box, sphere, cone or cylinder with a material and optional transform. |
| `compose_scene` | Combine a list of primitives with optional lights, a viewpoint and a background. |

### Granular Tools

Use the returned node IDs for subsequent operations in the same session. An X3D `DEF` is the name written to the document. It is distinct from the session’s node ID.

| Tool | Description |
|---|---|
| `create_node` | Create a node by type, optionally setting its initial fields. |
| `set_field` | Set a named field. Pass vectors as lists. |
| `add_child` | Attach or reparent a node. Use `container_field` for placements such as `baseTexture`. The server rejects cycles, incompatible placements and occupied single-node fields before detaching the child. |
| `add_route` | Connect two nodes using their tracking IDs. Each must have a DEF name. Run `validate_current_scene` to check field compatibility. |
| `def_node` | Assign or rename a DEF and update its USE and ROUTE references. |
| `use_node` | Create a USE reference to a named node. |
| `remove_node` | Remove a subtree and its dependent USE references and ROUTEs. |
| `get_scene` | Serialize the session’s scene as XML, JSON or ClassicVRML. |
| `reset_scene` | Clear the session’s scene and invalidate its node IDs. |

### Validation Tools

For document checks, supply either inline `content` or a local `path` over stdio. HTTP clients must send inline content.

| Tool | Description |
|------|-------------|
| `validate_x3d` | Validate an X3D document (XML or JSON) against the XSD schema. Accepts inline `content`, a `path` (stdio transport only) or a `blob_id`; `strict_json=true` applies the unmodified 4.0 JSON Schema (see [JSON modes](#validation-pipeline)). Returns pass/fail with detailed error messages. |
| `validate_current_scene` | Validate the current granular scene -- both the XSD schema check and the semantic checks. |
| `x3d_json_schema` | A node-restricted X3D 4.0 JSON Schema for structured output / constrained decoding: name the scene nodes (`nodes="Transform,Shape,Box"` or `preset="starter"`), get a schema of a few KB instead of the 503 KB full file. Documents that satisfy it also pass `validate_x3d` with `encoding="json"`. See `src/x3d_mcp/validation/llm_schema.py`. |
| `validate_semantic` | Run semantic checks beyond XSD: profile and component conformance (with the component statements to add), Shape completeness, empty groups, duplicate DEFs, USE/DEF consistency and ordering, containerField correctness, one node per SFNode field (`sfnode-multiple`), geodetic latitude and longitude in range (`geo-coordinate-range`), ROUTE validity (including Script/ProtoInstance interfaces, IMPORT names and set_X/X_changed aliases), ROUTE order (a ROUTE must follow the nodes it names, in the same scope), colour components outside 0..1 (including the cases the XSD patterns let through), H-Anim 2.0 joint and segment names (1.x aliases, prefixes, case variants), interpolator key lengths, naming conventions, missing Viewpoints, and the data checks matched to the Khronos glTF-Validator (USE type and cycles, per-vertex counts, face sizes, declared bounds, unit normals and rotation axes, clip distances, texture mappings, H-Anim skin weights; see `docs/GLTF-VALIDATOR-PARITY.md`), and the checks answering the USD rulebooks (manifold edges, zero-area faces, normals against the winding, unused and colocated points, coordinate precision, coincident shapes, rigid-body inertia, shared bodies, joint loops, colliders and their overlaps; see `docs/USD-VALIDATION-PARITY.md`), and OrientationInterpolator steps that play the other way, never turn, or sit on a half turn (`docs/ORIENTATION-STEPS.md`). Returns a markdown report. |
| `autofix_x3d` | Rewrite wrong or defaulted containerField values to the canonical field and return the corrected document. |
| `repair_x3d` | Apply every fix the validators name and return the repaired document: containerField corrections, a missing profile or version, the version raised to the lowest one that has every node used, the `<component>` statements the profile check asks for, DOCTYPE and schema location updated, the `https` XMLSchema-instance namespace corrected. Returns the list of changes with reasons, what is left for a human (`unfixable`), and the re-validation of the result. |
| `validate_schematron` | Run the [Web3D rules](docs/schematron.md) on local XML. Returns severity counts and up to 50 findings. |

### Conversion Tools

| Tool | Description |
|------|-------------|
| `convert_x3d` | Convert X3D between encodings. Reads xml or json (the X3D JSON encoding, as in `x3d-4.0-JSONSchema.json`) and writes xml, json or vrml. XML input goes through x3d.py, which can drop elements it has no class for; JSON input is converted to XML by the server's own writer, which keeps the scene as written (vrml is refused, naming the elements, when x3d.py would drop any). Takes `blob_id` and `return_mode` (see `docs/transfer-layer.md`). |
| `x3d_generation_schema` | A strict, small JSON Schema (about 30 to 50 KB for a profile) for generating a scene as JSON under a provider's schema-constrained decoding: closed objects, real field names, enumerated values, vector lengths. A first filter only: convert with `convert_x3d(from_encoding="json")`, then `validate_x3d` and `validate_semantic` decide. |

### Query Tools

| Tool | Description |
|---|---|
| `list_nodes` | List node types, optionally filtered by component. |
| `describe_node` | Look up fields, defaults, access types, supported children, container fields and authoring hints. |
| `list_components` | Return each component’s node names and count. |
| `list_profiles` | List profile names, descriptions and documentation links. |

### Example Archives

Search **4,038 catalogued examples** or include auxiliary scene files for a total of 16,630 records across seven Web3D collections. The index works offline. The models remain at their original source.

| Tool | Description |
|---|---|
| `search_examples` | Find examples by text, collection, component, node, encoding, pattern, split, schema result and license metadata. |

Try `search_examples` with these arguments.

```json
{
  "collection": "X3dForWebAuthors",
  "node": "TimeSensor",
  "pattern": "animation-chain",
  "encoding": "turtle",
  "catalogued": true,
  "limit": 5
}
```

Read the returned `uri` as an MCP resource to see the source and encoding links, component list, license declarations and QA results. Read `x3d://examples/index` for the snapshot version and totals. See [search and export](docs/example-archives.md) and the [dataset card](docs/archive-build.md).

### Semantic Query Tools

The query tools use X3D 4.0 by default. Pass `ontology_version="4.1"` for the draft ontology. Both are available as Turtle resources at `x3d://ontology/4.0` and `x3d://ontology/4.1`. See [scene queries and examples](docs/scene-queries.md) for questions about a model's triples and the ontology comparison. For example, `node_parents("Sphere")` identifies Shape's `hasGeometry` property, the ontology name for the `geometry` field, as a possible placement. Confirm candidate placements with the XML and semantic validators.

| Tool | Description |
|------|-------------|
| `query_ontology` | Run a SPARQL SELECT or ASK query against the X3D Ontology. Standard prefixes (x3d, owl, rdf, rdfs, dcterms, and `sc` for the optional spatial-cognition extension) are pre-declared. `include_extensions=true` also queries any [extension ontologies](#optional-extension-ontologies); `ontology_version` picks 4.0 (default) or the 4.1 draft. SERVICE and FROM clauses are refused. |
| `node_parents` | List the node types whose fields may legally contain a given node type, naming the admitting field -- a relationship query the X3DUOM index cannot answer. |
| `describe_ontology_term` | Describe an ontology class or property: labels, super/sub classes and properties, domains, ranges, inverses. |
| `query_scene_semantics` | Query supplied `scene_ttl` and the selected ontology together with SELECT or ASK. Use `scene:` for the scene's default namespace and `x3do:` for the ontology. Each call uses its own graph. |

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
| `render_current_scene` | Render the current granular scene to PNG via the same X\_ITE backend. |
| `document_x3d` | Generate a [static HTML listing](docs/model-documentation.md) with tooltips, DEF/USE navigation and event routing for a trusted model. |
| `speak_x3d` | Write a glass HAnim head that says a sentence, with sound, as its own file or inside a copy of an existing world (`world_path`). Returns paths, length and phonemes. Local stdio; needs Node and a [Glassvoice checkout](docs/speech.md). |

Both PNG tools run in local stdio mode and need [Playwright and Chromium](#optional-png-rendering). Pass `save_path` to also write a local copy.

### Scene Manipulation Tools

These tools return a modified XML document. Pass that result to the next tool and save the final XML yourself. On stdio, `content` can also be the path to an existing `.x3d` file.

| Tool | Description |
|---|---|
| `modify_x3d_node` | Update a node by DEF. Pass `field_changes` as a JSON object encoded as a string, such as `{"translation":[1,2,3]}`. The tool rejects unknown fields, node-valued fields, nulls and nested objects. Adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). |
| `remove_x3d_node` | Remove a node and its children by DEF name or by node type and index. |
| `move_x3d_node` | Reparent a named node. An empty `new_parent_def` moves it to the scene root. The tool rejects cycles. |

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

### Omniverse Tools (OpenUSD SimReady)

Every finished model can be an NVIDIA Omniverse asset, and any USD can become X3D. They need `pip install 'x3d-mcp[usd]'`; the `bridge` extra adds the drop test and the `simready` extra NVIDIA's validator. See [docs/usd-simready.md](docs/usd-simready.md).

| Tool | Description |
|------|-------------|
| `x3d_to_usd` | Write the SimReady USD: +Z up, metres, kilograms, meshes, UsdPreviewSurface and OpenPBR looks, bodies, masses, colliders, joints, labels, thumbnail, and one switch each for PhysX, Newton and MuJoCo. The file is read back and compared, judged by NVIDIA's `simready-validate`, and dropped on a floor in MuJoCo. `assumed` lists every value the X3D did not state. |
| `usd_to_x3d` | Turn `.usd`, `.usda`, `.usdc` or `.usdz` into X3D 4.0, physics and animation included. |
| `usd_round_trip` | X3D to USD to X3D to USD, every difference listed with both values. Writes nothing. |
| `simready_check` | Judge a USD that already exists. |
| `simready_annotate_x3d` | Write the facts SimReady asks for (author, licence, category, Wikidata code, masses, labels) into the X3D. Always registered. |

The same path runs from a command line, for one file or a folder: `python -m x3d_mcp.usd usd *.x3d -o assets --jobs 4`.

### Geo-BIM Tools (CesiumJS / 3D Tiles and IFC)

X3D says where a model is with `GeoLocation`; 3D Tiles says it with a root `transform`; IFC says what each part is. These tools keep the three in step. Standard library only, always registered. See [docs/geo-bim.md](docs/geo-bim.md) and the receipted demo, x3d.demo `docs/demos/geo-bim/v1/`.

| Tool | Description |
|------|-------------|
| `geo_place_x3d` | Wrap a scene in `GeoLocation` (`"GD" "WE"`, height above the WGS84 ellipsoid), add `component Geospatial 1`; refuses out-of-range (swapped) coordinates and a second placement. |
| `tileset_from_geo_x3d` | A geo-placed X3D + its glb -> a 3D Tiles 1.1 `tileset.json`: root = east-north-up at the geoCoords (the matrix CesiumJS `eastNorthUpToFixedFrame` returns), box from the glb's own vertices in the Z-up tile frame. |
| `ifc_features_glb` | A glb from x3d.loom ifc2x3d + x3d-blender-io -> `EXT_mesh_features` + `EXT_structural_metadata`: every IfcProduct a feature with GlobalId, class, name, storey, status, surface, role, pset, so CesiumJS picks, styles and hides by them. Transforms baked, triangles kept one for one. |
| `tileset_inspect` | What 3d-tiles-validator cannot see: where the root frame sits on Earth and whether it is ENU there, content outside its tile's box (with a hint when the box was written Y-up), b3dm 8-byte alignment, feature-table counts and properties. |

### Animation Tools

Animation tools operate on XML documents. They build on [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp).

| Tool | Description |
|---|---|
| `animate_x3d_node` | Add a TimeSensor, a field-appropriate interpolator and two ROUTEs. Repeating the call adds a new chain with unique DEF names and leaves the previous chain in place. |
| `add_x3d_route` | Check DEF names, field existence, access types and matching field types before inserting a ROUTE. |
| `x3d_animation_info` | Read an overview or request `interpolators`, `timesensor`, `routes` or `examples`. |

## MCP Prompts

These six prompts guide a client through a sequence of calls. They are adapted from [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp).

| Prompt | Argument | Description |
|--------|----------|-------------|
| `build_scene` | `description` | Step-by-step guide to build an X3D scene from scratch. Covers both workflow and granular paths, validation, and X3DOM rendering. |
| `audit_scene` | `content` | Audit existing X3D content for schema and authoring issues. Walks through `validate_x3d`, `validate_semantic`, `describe_node`, and the scene CRUD tools. |
| `semantic_audit` | `content`, `focus` | Audit what a scene means: `scene_to_rdf`, `sparql_scene`, `shacl_validate`, then `validate_x3d` / `validate_semantic`, with each verified finding recorded by `claim_append`. |
| `animate_scene` | `target_description` | Add animation. Walks through `x3d_animation_info`, `describe_node`, `animate_x3d_node`, validation, and rendering. |
| `make_simready` | `path` | Turn a finished model into an Omniverse asset: check the X3D, ask for the missing facts, `simready_annotate_x3d`, `x3d_to_usd`, and what to report. |
| `convert_to_x3dom` | -- | Convert X3D content to a browser-viewable X3DOM HTML page via `validate_x3d` and `x3dom_page`. |

## Dataset Pipeline

To export the [Example Archives metadata](docs/example-archives.md) and check split integrity, run the following command from the repository root.

```sh
python -m dataset.export_archives --output-dir build/example-archives
```

The three JSONL partitions, `qa.json` and `manifest.json` support retrieval and dataset research. Review each source license before training or redistributing models.

### Instruction examples

Run these commands from the checkout. They prepare JSONL training examples independently of the MCP server.

### Schema Normalization

Normalize mixed-type metadata fields and check the resulting records.

```bash
uv run python -m dataset.normalize input.jsonl output.jsonl --report
uv run python -m dataset.validate_schema output.jsonl
```

### Augmentation

Control instruction diversity, X3D mutation and the token budget.

```bash
uv run python -m dataset.augment base.jsonl augmented.jsonl \
    --ratio 5 --seed 42 \
    --instruction-diversity 0.5 \
    --x3d-mutation 0.3 \
    --max-tokens 8192
```

### Filtering

Filter by source and token budget.

```bash
uv run python -m dataset.filter input.jsonl output.jsonl --source original --max-tokens 8192
```

### Numeric Sequence Generation

Generate and validate examples with long numerical sequences for IndexedFaceSet, Extrusion and Interpolator nodes.

```bash
uv run python -m dataset.generate output.jsonl \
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

`create_geometry`, `compose_scene` and the granular scene use `Interchange`. `create_scene` accepts an explicit profile. When adding animation, scripting or other components to an existing document, check the declared profile yourself. The tools leave it unchanged.

Use `list_profiles` to explore Core, Interchange, CADInterchange, Interactive, Immersive, MedicalInterchange, MPEG4Interactive and Full.

### Components

Use `list_components` for the complete inventory or `list_nodes(component="Geometry3D")` for a single component. See the [node reference](docs/x3d-node-reference.md) for descriptions.

## Dependencies

[`pyproject.toml`](pyproject.toml) defines the installation requirements. [`ci/minimum.txt`](ci/minimum.txt) records the minimum direct runtime versions used for testing.

| Package | Version | Purpose |
|---------|---------|---------|
| `mcp` | >=1.29,<3 | MCP SDK. 1.29 is the first release with a fixed request-body cap; 2.x renamed FastMCP to MCPServer, which `x3d_mcp/mcp_compat.py` maps back, so both majors work |
| `x3d` | >=4.0.65.8,<5 | Official X3D scene construction and type validation |
| `lxml` | >=6.0 | XSD validation, Schematron validation, XSLT transforms |
| `xmlschema` | >=4.3 | Pure-Python XSD validation (fallback) |
| `jsonschema` | >=4.26 | JSON Schema validation for X3D JSON encoding |
| `rdflib` | >=7.0 | SPARQL queries over the bundled X3D Ontology and scene graphs |
| `pyshacl` | >=0.30,<1 | `shacl_validate`; its `owlrl` dependency runs the `rdfs` / `owl-rl` profiles of `rdf_infer` |
| `numpy`, `zstandard` | >=1.26, >=0.23 (optional `[splat]` extra) | Reading SPZ and PLY splat files (`splat_inspect`, `splat_chunk`); `zstandard` is for SPZ version 4 |
| `usd-core`, `numpy`, `pillow` | >=25.5, >=1.26, >=10 (optional `[usd]` extra) | X3D to OpenUSD SimReady and back |
| `simready-validate`, `simready-foundation-tier-core` | >=2026.10 (optional `[simready]` extra, Python 3.12 and 3.13) | NVIDIA's validator, run as a separate program by `x3d_to_usd` and `simready_check` |
| `saxonche` | `==12.10.1`, optional `xslt` extra | Local XSLT processing for `document_x3d` and `validate_schematron` |
| Node and Glassvoice | Node 20 or later and a local checkout (optional) | The simulated voice behind `speak_x3d`; see [docs/speech.md](docs/speech.md) |
| `packaging` | `>=24`, optional `dev` extra | Dependency-constraint checks in `ci/` |
| `playwright` | >=1.40 (optional `[render]` extra) | Headless Chromium for `render_image` / `render_current_scene` |
| X\_ITE | 16.9.1, pinned, loaded from jsDelivr at render time | WebGL engine behind `render_image`; set `X3D_MCP_XITE_JS` to a locally served `x_ite.min.js` for offline use (see Rendering offline) |
| `x3d-view` | from x3d.wgpu, `cargo build --release` (optional) | Renderer behind `render_aovs`; runs headless on Vulkan, Metal, DX12 or Mesa lavapipe |

### Rendering offline

`render_image` loads X\_ITE from jsDelivr, pinned to one version so renders do not change under a running server. X\_ITE fetches its component modules lazily relative to that script URL, so on a host without internet access serve the package locally and point the server at it:

```bash
npm install x_ite@16.9.1
npx serve node_modules/x_ite/dist          # serves x_ite.min.js and assets/
export X3D_MCP_XITE_JS=http://127.0.0.1:3000/x_ite.min.js
```

Any URL that serves `x_ite.min.js` with its `assets/` directory beside it works, including a path on the same server.

## Docker

Build the HTTP server with [`Dockerfile`](Dockerfile) and publish its port only on the local machine.

```bash
docker build -t x3d-mcp .
docker run --rm -p 127.0.0.1:8000:8000 x3d-mcp
```

Use the [HTTP endpoint and health check](#streamable-http-transport) above. See [self-hosting](DEPLOYMENT.md) for the Docker integration check and shared deployment considerations. Docker Compose uses the separate [test image](Dockerfile.test).

## Testing and Evaluation

Run the standard suite from the checkout with either uv or [Docker Compose](https://docs.docker.com/reference/cli/docker/compose/up).

```bash
uv run --extra dev python -m pytest -q
```

```bash
docker compose up --build --exit-code-from app
```

Both configurations omit browser and SaxonC dependencies by default. Tests requiring a real stylesheet run only when the corresponding local file is configured. To include the headless rendering tests, install Chromium and run with both extras.

```bash
uv run --extra render python -m playwright install chromium
uv run --extra dev --extra render python -m pytest -q
```

[GitHub Actions](.github/workflows/test.yml) tests Python 3.12 with the [minimum runtime dependencies](ci/minimum.txt) and Python 3.14 with the latest compatible runtime releases, Chromium and the pinned SaxonC version. It also runs the Docker test suite and checks the production image with [two HTTP clients](ci/check_http.py).

After [installing the wheel](#install-a-local-wheel), run [`ci/check_install.py`](ci/check_install.py) from outside the checkout. It checks the package namespace and exercises both entry points over stdio.

```bash
(
  repo="$PWD"
  . .venv-wheel/bin/activate
  cd .. && python -I "$repo/ci/check_install.py"
)
```

The evaluation commands measure which checks detect example faults and compare ontology predictions with XSD validation.

```bash
uv run python -m evaluation.ablation_matrix
uv run python -m evaluation.cross_validate_ontology --ontology-version both
```

### Checking mesh diagnostics against the Example Archives

Start with the repository examples, or point the scanner at locally downloaded [Web3D Example Archives](https://www.web3d.org/x3d/content/examples/X3dResources.html#Examples).

```bash
uv run python -m evaluation.coordindex_archives examples/scenes
uv run python -m evaluation.coordindex_archives --verbose path/to/X3dExamples*.zip
```

See the [results for seven archives](docs/roadmap.md#archive-results). The scanner reads individual XML scenes, directories and ZIP files in place without rendering or following external references. It reports parse failures separately from mesh diagnostics. Use `--verbose` for individual findings. If a trusted archive exceeds the XML parser’s attribute size limit, rerun it with `--large-files`.

`IndexedFaceSet` checks cover known index bounds and malformed faces. The checker skips bounds it cannot determine because a prototype, IS binding or ROUTE supplies the data. A face with fewer than three distinct indices is an error. Other repeated indices within a face trigger a warning. Reports for degenerate faces and repeated vertices give the count and up to three zero-based face numbers per mesh. Distinct indices at coincident positions require a separate geometry check.

## Reference Documentation

| Document | Description |
|----------|-------------|
| [docs/roadmap.md](docs/roadmap.md) | Planned work and issue tracking |
| [docs/releasing.md](docs/releasing.md) | Build and verify a release candidate, then promote tested distributions manually |
| [docs/x3d-standard-overview.md](docs/x3d-standard-overview.md) | ISO standards, scene graph architecture, profiles, components, field types, execution model |
| [docs/x3d-file-structure.md](docs/x3d-file-structure.md) | Minimal valid files (XML/JSON/VRML), DOCTYPE declarations, encoding rules, 4-layer validation |
| [docs/x3d-node-reference.md](docs/x3d-node-reference.md) | All ~260 nodes organized by component with descriptions |
| [docs/x3d-examples.md](docs/x3d-examples.md) | Code patterns from hello world through PBR and animation. Links to 4,142+ Web3D example scenes |
| [docs/x3d-tools-and-references.md](docs/x3d-tools-and-references.md) | URLs for schemas, DTDs, X3DUOM, validators, viewers, converters, libraries |
| [docs/x3d-validation-strategy.md](docs/x3d-validation-strategy.md) | Design notes covering XSD, container fields and optional Schematron integration |
| [docs/ecosystem-research.md](docs/ecosystem-research.md) | Survey of existing tools, Python vs TypeScript analysis, community resources |
| [docs/transfer-layer.md](docs/transfer-layer.md) | Large scenes: the blob store, `/blob` upload routes, `blob_id` / `return_mode` on the tools, operator settings |
| [docs/semantic-web-tools.md](docs/semantic-web-tools.md) | Scenes as RDF: `scene_to_rdf` conventions and fidelity, `sparql_scene`, the `x3d-core` SHACL shapes, `rdf_infer`, `ontology_vs_gate`, `instrument`, limits |
| [docs/speech.md](docs/speech.md) | Talking heads: `speak_x3d` setup, the three kinds of file, adding a voice to a world, limits, what was verified |
| [docs/scene-brief.md](docs/scene-brief.md) | `scene_brief`: a budgeted, trust-tiered scene description; the facets, the budget ladder, what is kept out and why, limits, what was measured |
| [docs/scene-evidence.md](docs/scene-evidence.md) | `scene_evidence`: the quote behind a value, checked by code; the verdicts, the field forms, what is kept out, limits, what was measured |
| [docs/splats.md](docs/splats.md) | Gaussian splats: `splat_inspect`, `splat_chunk`, the chunked envelope, the oversize verdict of `validate_x3d`, limits, what was and was not verified |
| [docs/usd-simready.md](docs/usd-simready.md) | X3D to OpenUSD SimReady and back: tools, command line, what crosses, where a file states each fact, limits |

## External References

- [X3D Specification (v4.1 draft)](https://www.web3d.org/specifications/X3Dv4Draft/ISO-IEC19775-1v4.1-CD/Part01/Architecture.html)
- [X3D Specification (v4.0)](https://www.web3d.org/specifications/X3Dv4Draft/ISO-IEC19775-1v4-WD2/Part01/Architecture.html)
- [X3D Tooltips (HTML)](https://www.web3d.org/x3d/tooltips/X3dTooltips.html)
- [X3D Tooltips Profile (XML)](https://www.web3d.org/x3d/tooltips/x3d-4.0.profile.xml)
- [X3D Examples Archive](https://www.web3d.org/x3d/content/examples/X3dForAdvancedModeling)
- [X3D Resources](https://www.web3d.org/x3d/content/examples/X3dResources.html)
- [X3D Schemas and DTDs](https://www.web3d.org/specifications)
- [X3D Unified Object Model](https://www.web3d.org/specifications/X3DUOM.html)
- [X3D Schematron QA](https://www.web3d.org/x3d/tools/schematron/X3dSchematron.html)
- [X3D JSON Encoding (19776-5)](https://www.web3d.org/documents/specifications/19776-5/V3.3/Part05/concepts.html)
- [x3d.py Python Package](https://www.web3d.org/x3d/stylesheets/python/python.html)
- [MCP Specification](https://modelcontextprotocol.io/specification/2025-11-25)
- [FastMCP Documentation](https://gofastmcp.com/servers/tools)
- [Web3D Consortium](https://www.web3d.org)

## Acknowledgments

These features draw on guidance from **Nikhil Narra** ([@niknarra](https://github.com/niknarra)), **Nicholas Polys** ([@npolys](https://github.com/npolys)), and **Don Brutzman** ([@brutzman](https://github.com/brutzman)) of the Web3D Consortium and X3D AI Working Group.

- **Semantic validation** (Validation Tools, Layer 4 of the pipeline) — DEF/USE consistency, ROUTE validity, Shape completeness, empty-group detection, missing-Viewpoint advisory
- **Animation tools** — TimeSensor + Interpolator + ROUTE chain auto-generation, single ROUTE insertion with type checking, animation reference docs
- **X3DOM rendering** — standalone HTML page wrapper for browser preview
- **Scene CRUD** — modify/remove/move operations on serialized X3D content with cycle detection
- **MCP guided prompts** — `build_scene`, `audit_scene`, `animate_scene`, `convert_to_x3dom`

The reference implementation is [niknarra/x3d-mcp](https://github.com/niknarra/x3d-mcp). Two related publications explore performance testing and spatial reasoning.

- Nikhil Narra, Anuj Marisetty, Nicholas Polys, and Ben Sandbrook. **X3Test: A Headless Browser-Based Framework for Automated Performance Benchmarking of X3D/X3DOM Scenes.** *Proceedings of the 30th International Conference on 3D Web Technology (Web3D '25)*, Siena, Italy, September 9–10, 2025. ACM, ISBN 979-8-4007-2038-3. [doi:10.1145/3746237.3746315](https://doi.org/10.1145/3746237.3746315) — 3rd place, Web3D 2025 Tools Competition. See the [VT-Visionarium/X3Test](https://github.com/VT-Visionarium/X3Test) repository and the [VTechworks copy](https://vtechworks.lib.vt.edu/items/471dddd8-7665-4e6f-a8f5-7f9276213835).
- Earlier work on visual and spatial knowledge in LLMs appeared under [doi:10.1145/3665318.3677159](https://doi.org/10.1145/3665318.3677159), with the [LLM-generated X3D Model Browser](https://metagrid1.sv.vt.edu/~bsandbro/x3dgen/all_models) as an empirical artifact.

Coordination continues via the X3D AI Working Group ([ai@web3d.org](https://web3d.org/mailman/listinfo/ai_web3d.org)) and the Web3D Consortium.

## License

[Web3D Consortium Open-Source License](https://www.web3d.org/license) — see [LICENSE](LICENSE).
