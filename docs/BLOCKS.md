# Blocks — reusable pipeline sources

A **block** is a self-contained pipeline subgraph that can be inserted into any
blueprint as a unit: `extract → transform → publish`, with its own parameters and
optional data files. Use it for recurring source models — headcount, terminations,
new hires, internal mobility, badge swipes — and for spreadsheet feeds.

Blocks are the drag-in counterpart of the Data Flow palette. They live under the
workspace, next to projects and themes, so they travel with the same governance.

```
workspace/blocks/<slug>/
├── block.json
└── data/            # optional assets referenced by extract nodes
```

## Contract

```jsonc
{
  "schema": "blueprint-studio/block/1",
  "slug": "headcount",
  "name": "Headcount (HRIS)",
  "description": "",
  "updated": "2026-12-09T02:00:00Z",
  "source": { "blueprint": "westwyk_board_report", "savedAt": "…" },
  "params": [ { "name": "period", "type": "string", "default": "2026-11" } ],
  "nodes": [ /* pipeline nodes; ids are local: b1, b2, … */ ],
  "edges": [ { "id": "be1", "from": "b1", "to": "b2" } ],
  "outputs": [ { "name": "headcount", "columns": [] } ]
}
```

- At least one `publish` node is required; each publish node becomes an output.
- Only params referenced as `${name}` inside node configs are captured.
- Node ids are local to the block and remapped on insert (`b1 → p8`).

## Insert semantics

1. **Dedupe** — if a block output name is already published in the target flow,
   insertion is a no-op (`reason: "already_present"`). Blocks are idempotent.
2. **Collision guard** — if any block relation name already exists, insertion
   aborts with `name_collision`. Silent renames would break downstream SQL.
3. **Ids** — new nodes continue the target's `p<N>` sequence; edges get fresh
   `e<N>` ids.
4. **Wiring** — with `after=<nodeId>`, the block's single root is connected from
   that node. Multiple roots produce an `ambiguous_root` warning instead of a guess.
5. **Params** — missing parameters are appended to the blueprint; existing
   defaults win. A type mismatch is reported, not overwritten.
6. **Assets** — files under the block's `data/` are copied to
   `<blueprint parent>/data/<slug>/` and config paths rewritten accordingly,
   because pipeline paths resolve from the blueprint's parent directory.
7. **Marker** — inserted nodes carry `block: <slug>`; saving that flow again
   strips the marker so blocks do not nest recursively.

## CLI

```bash
# list
PYTHONPATH=engine python -m blueprint_studio.agent blocks --workspace workspace --pretty

# freeze nodes p1..p3 of a blueprint into a block (copies data/ assets)
PYTHONPATH=engine python -m blueprint_studio.agent block-save report.blueprint.json \
  --nodes p1,p2,p3 --slug headcount --name "Headcount" --workspace workspace

# expand a block into a flow, wiring its input from p7
PYTHONPATH=engine python -m blueprint_studio.agent block-insert report.blueprint.json headcount \
  --workspace workspace --after p7 --out report.updated.json --pretty
```

`block-insert` returns the full updated blueprint under `blueprint` unless
`--out` is supplied.

## HTTP

| Method & path | Body | Response |
| :--- | :--- | :--- |
| `GET /api/blocks` | — | `{ ok, count, blocks: [ { slug, name, description, params, outputs, nodeCount } ] }` |
| `POST /api/blocks/insert` | `{ blueprint, slug, after? }` | `{ ok, inserted, paramsAdded, assets, warnings, blueprint }` |
| `POST /api/blocks/save` | `{ blueprint, nodeIds, slug, name?, description? }` | `{ ok, slug, path, nodes, edges, outputs, params, assets, warnings }` |

## Studio UI

The Data Flow palette renders a **My Blocks** group above the ELT nodes.

- Click a block to insert it; if a node is selected, the block wires into it.
- **Save upstream as block…** freezes the selected node and all of its ancestors,
  which is the fast path for turning an existing source model into a reusable block.

## Limits

- Blocks carry no schema guarantees until run: `outputs[].columns` is filled only
  when a block is authored with column information. A `dryrun` (DESCRIBE at each
  node) is the planned drift check.
- `python` transform nodes travel as source code inside `block.json`; review blocks
  before sharing them outside the workspace.
