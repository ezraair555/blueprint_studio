---
name: figma-import
description: Import local Figma .fig, .svg, or exported .json files, or a Figma URL, into editable Blueprint Studio frames with local vector/image fallbacks and optional source-reference/fidelity review. Use for Figma-to-Blueprint work while keeping local files offline and tokens ephemeral.
---

# Figma import

Turn a Figma design into editable Blueprint frames while being explicit about
which nodes are native, raster fallbacks, or placeholders. `.fig`, `.svg`, and
`.json` imports are local-only. Only the URL path uses the network.

## Choose the route

| Input | Route | Network/token | Reference behavior |
|---|---|---|---|
| `.fig` | Local Kiwi decoder + CairoSVG vector fallbacks | None | Single-frame files can attach embedded `thumbnail.png`; multi-frame thumbnail is file-level only |
| `.svg` | Local SVG importer | None | Single-frame SVG render can be attached |
| Figma-exported `.json` | Local REST-document conversion | None | No automatic source render |
| Figma URL/key | Figma REST API + image downloads | Required; read-only token | Per-frame source renders when workspace dirs are supplied |

Never ask for a token for a local `.fig`, `.svg`, or `.json`.

## Workflow

### Local files

1. Confirm extension and immutable source bytes. Use `.fig` for richest local
   geometry; use `.svg` only when the design has simple shapes/text. SVG text
   is editable only when it remains `<text>` rather than outlined paths.
2. Import and attach a local reference when supported:

   ```python
   from pathlib import Path
   import json

   from blueprint_studio.figma import import_figma_file

   source = Path("path/to/design.fig")
   workspace = Path("workspace")
   blueprint, report = import_figma_file(
       source.name,
       source.read_bytes(),
       imports_dir=workspace / "imports",
       workspace_dir=workspace,
   )
   out_dir = Path("work/import") / blueprint["meta"]["slug"]
   out_dir.mkdir(parents=True, exist_ok=True)
   out_path = out_dir / f"{blueprint['meta']['slug']}.blueprint.json"
   out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
   (out_dir / "import-report.txt").write_text("\n".join(report), encoding="utf-8")
   print("\n".join(report))
   ```

   The JSON-only CLI also works for a quick local conversion:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent figma-import path/to/design.fig --pretty
   ```

   The agent CLI does not pass workspace directories, so use the Python API
   above when the embedded-thumbnail reference/fidelity report is required.
3. Review vector fallbacks and placeholders. Local `.fig` decoding handles
   `fillGeometry`, `strokeGeometry`, and `vectorNetworkBlob`; CairoSVG produces
   PNG fallbacks for complex vectors. Missing images and unsupported nodes are
   warnings, not silent successes.

### Figma URL

1. Use a read-only personal access token supplied through the runtime. Never
   hardcode it, write it to a file, include it in a blueprint, or print it.
2. Prefer the Studio's authenticated local endpoint or the Python API. For a
   CLI conversion:

   ```bash
   PYTHONPATH=engine python -m blueprint_studio.agent figma-url \
     "https://www.figma.com/design/<key>/File-Name" \
     --token "$FIGMA_TOKEN" --pretty
   ```

   For per-frame source references/fidelity, call the Python API with
   `include_reference=True`, `imports_dir`, and `workspace_dir`:

   ```python
   from blueprint_studio.figma import figma_api_import

   blueprint, report = figma_api_import(
       "https://www.figma.com/design/<key>/File-Name",
       token,
       include_reference=True,
       imports_dir=workspace / "imports",
       workspace_dir=workspace,
   )
   ```

3. Confirm the token was sent only to `api.figma.com`. Image downloads go to
   Figma's HTTPS image hosts without the token header. Redirects and non-HTTPS
   asset URLs are rejected. Do not persist signed asset URLs.

## Review and handoff

- Auto-layout becomes fixed geometry; components/instances become frames or
  groups, not live variants.
- Variables, prototyping, blend modes, effects, and constraints are not live
  Blueprint objects.
- Check text substitution/font metrics, vector fallback visibility, image
  fills, frame order, and placeholder warnings.
- Apply **Themes → Apply theme tokens to canvas** only when the user wants
  imported colors tied to the theme.
- Stage the new blueprint under `work/import/`; do not overwrite an existing
  project or claim bindings survive re-import.

## Verification

- Local `.fig`/`.svg` imports produced no network access.
- Report accounts for vector fallbacks, placeholders, and missing images.
- `agent validate work/import/<slug>/<slug>.blueprint.json --pretty` returns
  `ok: true` after staging.
- Frame count and source ids/names match the design; a sample render shows
  nonblank illustrations and expected text.
- Reference/fidelity coverage is stated: per-frame for URL imports with
  workspace dirs, thumbnail-only for eligible single-frame `.fig`, otherwise
  absent.
- No token appears in files, reports, shell history snippets, or manifests.

## Output contract

Return staged blueprint path, route used, frame/text/image/vector-fallback/
placeholder counts, theme choice, reference/fidelity coverage, validation and
sample-render evidence, and manual cleanup. Never claim a lossless Figma round
trip.

See [smart-import](../smart-import/SKILL.md) for common staging rules and
[Figma Import](../../../docs/FIGMA_IMPORT.md) for the detailed support and
privacy matrix.
