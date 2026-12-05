# Figma Import — Start in Figma, Finish in Blueprint Studio

Blueprint Studio can start from a Figma design and turn it into an editable
blueprint that uses the same Design, Data Flow, Themes, and Blueprint & Build
workflow as a from-scratch project. Three input paths are supported, with
different fidelity and privacy characteristics.

## Support matrix

| Input | Fidelity | Network | Best for |
|---|---|---|---|
| **Figma URL + personal access token** | Highest available; uses Figma's REST document tree | Required; token sent only to `api.figma.com` via the local engine | Editable production work |
| **`.fig` upload** | Best effort; decoded locally with the pure-Python Kiwi decoder | None | Offline handoff and quick starts |
| **`.svg` upload** | Basic shapes and text are editable; complex paths become vector images | None | Simple frames, icons, and illustrations |

### What becomes editable

- Pages/canvases and top-level frames
- Rectangles, rounded rectangles, ellipses, lines, and basic SVG shapes
- Text characters, font family, size, weight, italic, and alignment
- Solid fills, strokes, opacity, visibility, corner radius, and rotation
- Groups/frames with parent-relative geometry
- Theme colors and fonts extracted from the design

### What is approximated

- Figma vectors, boolean operations, stars, polygons, and complex SVG paths are
  preserved as visible placeholders or embedded vector images. Their original
  type is recorded in `intent`; they are not silently dropped.
- Image paints and unresolved image references become image placeholders with
  a warning. Re-link the image from the Design inspector.
- Auto-layout is imported as fixed geometry, not as a live constraint system.
- Components/instances become frames/groups; variants, prototyping, variables,
  blend modes, effects, and constraints are not live Blueprint Studio objects.
- SVG text is editable only when the SVG contains `<text>` elements. Export
  from Figma with text outlining disabled, or use the Figma URL path.

## Figma URL import

1. In Figma, create a personal access token with read access to the file.
2. In Blueprint Studio choose **File → Import from Figma URL…**.
3. Paste the file URL or key and the token.
4. The local engine fetches the file from `https://api.figma.com/v1/files/<key>`
   and converts it. The token is never written to the blueprint, logs, or
   workflow manifests.

For a CLI-driven import:

```bash
PYTHONPATH=engine python -m blueprint_studio.agent figma-url \
  "https://www.figma.com/design/<key>/My-File" \
  --token "$FIGMA_TOKEN" --pretty
```

## Local `.fig` and `.svg` import

Use **File → Import PDF / PPTX / DOCX / XLSX / HTML / Figma…**, or drag a
`.fig`/`.svg` file onto the Design canvas. `.fig` files are decoded entirely on
the local machine; no Figma account or network call is required.

The `.fig` decoder supports raw `fig-kiwi` streams and ZIP containers with
`canvas.fig`. It handles DEFLATE and zstd segments, bounds-checks the binary
input, and rejects malformed archives. Very large files and unsupported node
types are reported rather than causing silent data loss.

## After import

1. Review the import report and replace any placeholders.
2. Apply **Themes → Apply theme tokens to canvas** so imported colors follow
   future theme edits.
3. Use **Data Flow** to add extracts, transforms, quality checks, and published
   datasets. CSV/XLSX imports can be saved directly as Data Flow sources.
4. Bind KPIs, tables, and charts to published datasets.
5. Use **Blueprint & Build → Prepare Agent Workflow** to generate
   `pipeline.py`, `build_all.py`, `BLUEPRINT.md`, `THEME.md`,
   `AGENT_RUNBOOK.md`, prompts, and manifests.
6. Render, verify, and reproduce the document from the portable workflow
   directory.

## Privacy and security

- `.fig` and `.svg` imports are local-only.
- Figma URL imports contact only `api.figma.com`; redirects are rejected.
- Tokens are never persisted, returned, or logged.
- Imported files are subject to the same size limits, path containment, and
  authenticated API rules as other Blueprint Studio imports.
