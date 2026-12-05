# Trust, Metrics & Document QA

Blueprint Studio's trust layer makes a document defensible: every number can
be traced, every AI-written claim can cite evidence, and every build can be
scored before it reaches a client.

## Certified metrics

Declare metrics once in `blueprint.metrics` (or in Blueprint & Build → Quality
& Metrics):

```json
{
  "id": "revenue",
  "label": "Revenue",
  "dataset": "kpis",
  "column": "revenue",
  "agg": "sum",
  "format": "${:,.0f}",
  "owner": "Finance",
  "formula": "sum(revenue)",
  "source": "finance.duckdb",
  "refresh": "monthly",
  "target": 1250000,
  "warnBelow": 1000000
}
```

- Bind a KPI with `bind.metric: "revenue"`; the engine computes the value and
  records lineage to the dataset, producing pipeline node, formula, owner, and
  refresh policy.
- `metrics.json` stores definitions, computed values, and lineage.
- `agent metrics-validate` / `metrics-compute` and `/api/metrics/*` expose the
  same checks to automation.

## Evidence-bound narrative

AI prompts now carry metric definitions, computed values, lineage, and
`allowedValues`. `ai_answers.json` entries may include citations:

```json
{
  "answers": [
    {
      "node_id": "n_summary",
      "text": "Revenue reached $1.25M, ahead of plan.",
      "citations": ["revenue", "revenue_plan"]
    }
  ]
}
```

`apply_ai_answers` stores citations on the layer. The QA gate warns when
citations are missing or when an AI-written number is not found among
certified metric values, dataset values, parameters, or dates.

## Document QA

Run QA from Blueprint & Build, `/api/qa`, `agent qa`, or automatically during
`build`/`run_workflow`. Checks include:

- **Structure:** missing frames, empty frames, out-of-bounds layers
- **Readability:** text overflow risk, table clipping risk, small text
- **Data:** unbound widgets, missing/empty datasets, metric definition errors
- **Narrative:** fallback text, missing citations, unsupported numeric claims
- **Accessibility:** low contrast (<4.5:1) and undersized text
- **Outputs:** missing or empty rendered files

The result is `qa_report.json` with `score`, `status`, and individual checks.
Treat `fail` as a release blocker.

## Review and version history

- Set a blueprint to **Draft**, **In review**, or **Approved** in Blueprint &
  Build. Status history is stored in `meta.review`.
- **Save version** writes an immutable snapshot under
  `workspace/versions/<slug>/` with an index and SHA-256 hash.
- **History** restores any prior version.
- CLI: `agent snapshot`, `agent versions`, `agent review-status`.

## Scenario comparison

Capture named scenarios with parameters, dataset fingerprints, and metric
values. Compare any two to see metric deltas, percentage changes, parameter
changes, and dataset changes. Use this for budget vs actual, forecast vs plan,
or period-over-period analysis.

## Reusable templates

Save a frame as a template and insert it into any page. Templates are local
JSON files under `workspace/templates/` and keep the full frame geometry,
children, bindings, and AI prompts, so a proven page design becomes reusable
intellectual property.

## The release gate

A world-class deliverable should pass all of these before distribution:

1. `metrics.json` validates with no errors.
2. `qa_report.json` status is `pass` (or explicitly accepted warnings).
3. Every AI-written number has a citation.
4. The blueprint is `approved` and snapshotted.
5. `verify_workflow` reports no missing or changed files.
