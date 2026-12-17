"""Global, human-editable data rules for Blueprint Studio agents.

The canonical file is ``<workspace>/DATA_RULES.md``. It is intentionally
Markdown so a person can review it in Data Flow and an agent can read the
same text. Project-level ``brief.aiRules`` may add constraints, but must not
weaken these global rules.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_RULES_FILENAME = "DATA_RULES.md"
DATA_RULES_BACKUP_DIR = ".data-rules-backups"
MAX_DATA_RULES_BYTES = 256 * 1024

DEFAULT_DATA_RULES = """# Global Data Rules

> **Scope:** every Blueprint Studio project in this workspace. Read these rules
> before profiling, filtering, sorting, joining, aggregating, or publishing data.
> Project-specific `brief.aiRules` may add constraints; they must not weaken
> these rules. If a rule conflicts with the source evidence, stop and ask.

## 1. Source of truth and provenance

- Treat source files and databases as **read-only**. Never mutate a source while reporting.
- Name the source of truth before analysis: file/table, query or sheet, extraction time, and reporting period.
- Keep raw inputs unchanged. Put cleaned/derived data in a separate dataset.
- Every reported number must trace to a source column, query, or certified metric. **Never invent, estimate, or silently interpolate a value.**
- Record row counts and source hashes in `manifest.json` when a manifest is available.
- Prefer stable, explicit column names over positional references. Do not assume column order.

## 2. Understand before transforming

1. Profile each dataset before using it: row count, columns, inferred types, null counts, distinct counts, min/max, and representative samples.
2. Identify the **grain** (what one row means), candidate keys, date/period columns, units, and category domains.
3. Check duplicate keys and duplicate total rows before aggregating. A source may contain both detail and subtotal rows.
4. Distinguish numeric fields from display-formatted fields. Charts need numbers; tables may need formatted strings.
5. State assumptions about ambiguous columns instead of guessing silently.

## 3. Filtering

- Write explicit predicates in SQL or a `filter` node. Never drop rows implicitly because a chart looks crowded.
- Record the row count **before and after** each material filter; explain material exclusions.
- For dates, state the timezone and whether endpoints are inclusive. Prefer half-open ranges: `>= start` and `< end`.
- Handle nulls deliberately: `IS NULL`, `IS NOT NULL`, or a documented `COALESCE`. Do not assume `NULL = NULL` or that null means zero.
- Filter to the reporting period before computing totals, trends, or rankings.
- Use allowlists for categories when the valid set is known; report unexpected values instead of silently discarding them.
- Keep exclusions auditable: use a reason column or a separate excluded dataset when practical.

## 4. Sorting and limiting

- Never rely on natural row order. Use an explicit `ORDER BY`/sort for any ranked, "latest", "top", or displayed list.
- Make sorts deterministic: include a stable tie-breaker such as a unique id after the primary sort keys.
- State direction and null placement. Default to `NULLS LAST` for rankings unless the domain says otherwise.
- Apply `LIMIT`/top-N only **after** filtering and sorting. Preserve chronological order for time series.
- When sampling, say how the sample was chosen and how many rows were excluded.

## 5. Aggregation and metrics

- Aggregate at the declared grain. Group by every non-aggregated dimension.
- Use `sum`/`avg` only on numeric measures; use `count` for row counts and `count(distinct ...)` for entities.
- Compute ratios from aggregated numerators and denominators (`sum(a)/sum(b)`), not the average of row-level ratios unless that is the defined metric.
- Guard division by zero with an explicit rule; return a gap or null, not an invented number.
- Keep percentages in one documented representation (fraction or percentage points) end to end.
- Keep currency, units, and period labels explicit. Do not add unlike units or mix nominal and inflation-adjusted values.
- If a metric has a certified definition in `metrics`, use it rather than re-deriving the number.

## 6. Cleaning and type conversion

- Trim text, normalize whitespace, and clean column names consistently; preserve an original-value column when cleaning changes meaning.
- Preserve identifiers as strings when leading zeros or non-numeric characters matter.
- Parse dates with an explicit format/timezone when inference is ambiguous. Reject impossible dates visibly.
- Do not silently coerce bad values to null or zero. Count and report conversion failures.
- Standardize category labels only with a documented mapping; retain unmapped values for review.

## 7. Missing data, duplicates, and outliers

- Missing periods are **gaps**, not zeros. Show the gap in the output and manifest.
- Deduplicate on declared business keys, and state which record survives (latest, first, or most complete).
- Flag outliers with an explicit rule (range, IQR, z-score, or domain threshold). Do not delete them without a reason.
- Never forward-fill, backfill, or interpolate silently. Any imputation requires a documented method and a visible marker.

## 8. Joins and dataset shape

- Declare join keys, join type, and expected cardinality before joining. Verify row counts after the join.
- Investigate many-to-many joins before using their aggregates; they often duplicate measures.
- Use `left` joins when the left population must be preserved; report unmatched rows.
- Publish stable, descriptive dataset names. Keep one dataset per grain or purpose.
- Prefer explicit `SELECT` lists over `SELECT *` for published outputs.

## 9. Validation and output contract

Before publishing or binding a dataset, verify:

- required columns exist with the expected types;
- required keys are non-null and unique where the grain demands it;
- row counts reconcile to the source after documented filters;
- there are no duplicate totals or unintended null measures;
- numeric ranges and category values are plausible;
- preview rows match the intended filter and sort.

Publish numeric and display-ready datasets separately when both charts and formatted tables need them. Keep column order stable, and record the period and generation time.

## 9b. Tidy-Long & Grain Contract (Stage 1 Foundation)

- Produce analysis-ready **tidy-long, Excel-friendly** tables: one row per observation, one column per variable, no merged cells, no pivot-shaped totals, and no formatting baked into numeric cells.
- Declare a stable **grain** per published table (e.g., `period, department, metric`) and enforce multi-column uniqueness on that grain.
- Include an explicit `period` column (`YYYY-MM` or ISO date) on every fact table so monthly/quarterly runs filter by parameter (`${period}` / `{{period}}`) without rewriting SQL.
- Keep dimension columns as clean categoricals and measure columns as typed numbers (`value` + optional `unit`).

## 10. Safety and review

- Do not expose secrets, tokens, or unnecessary personal data in logs, prompts, previews, or exported documents.
- Do not call external services, send email, or publish externally unless the user requested it.
- When a rule changes a number, say what changed and why. When evidence conflicts, stop and ask rather than choosing silently.
- Preserve these rules when generating a bundle or agent runbook. Project-specific rules may tighten them, not relax them.

## Agent checklist

`profile -> declare grain -> filter (with counts) -> sort (deterministic) -> aggregate -> validate -> publish -> document`

When adding a rule, use this template so it remains actionable:

```markdown
## Rule: <short name>
- **Applies to:** <datasets, columns, or stage>
- **When:** <condition or trigger>
- **Do:** <required action>
- **Do not:** <anti-pattern to avoid>
- **Verify:** <observable check>
- **Example:** <small concrete example>
```
"""


def default_workspace_dir() -> Path:
    """Return the repository's default Studio workspace directory."""
    return Path(__file__).resolve().parents[2] / "workspace"


def rules_path(workspace_dir: str | Path | None = None) -> Path:
    root = Path(workspace_dir).expanduser().resolve() if workspace_dir else default_workspace_dir()
    return root / DATA_RULES_FILENAME


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _payload(path: Path, markdown: str) -> dict[str, Any]:
    raw = markdown.encode("utf-8")
    return {
        "ok": True,
        "exists": True,
        "file": DATA_RULES_FILENAME,
        "path": str(path),
        "markdown": markdown,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "updatedAt": _utc_iso(path.stat().st_mtime),
        "backupDir": str(path.parent / DATA_RULES_BACKUP_DIR),
    }


def read_data_rules(
    workspace_dir: str | Path | None = None,
    *,
    create: bool = True,
) -> dict[str, Any]:
    """Read the global Markdown rules, seeding the default document if missing."""
    path = rules_path(workspace_dir)
    if not path.exists():
        if not create:
            # Read-only callers (agent inspect/describe) must not write files.
            # Return the built-in rules so the agent still has guidance, and
            # mark that no workspace file exists yet.
            return {
                "ok": True,
                "exists": False,
                "file": DATA_RULES_FILENAME,
                "path": str(path),
                "markdown": DEFAULT_DATA_RULES,
                "sha256": hashlib.sha256(
                    DEFAULT_DATA_RULES.encode("utf-8")
                ).hexdigest(),
                "bytes": len(DEFAULT_DATA_RULES.encode("utf-8")),
                "updatedAt": None,
                "backupDir": str(path.parent / DATA_RULES_BACKUP_DIR),
            }
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, DEFAULT_DATA_RULES)
    return _payload(path, path.read_text(encoding="utf-8"))


def save_data_rules(
    markdown: str,
    workspace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate and atomically save the global Markdown rules.

    A timestamped copy of the previous document is kept under
    ``<workspace>/.data-rules-backups/`` before replacement.
    """
    if not isinstance(markdown, str):
        raise ValueError("'markdown' must be a string.")
    if not markdown.strip():
        raise ValueError("Data rules cannot be empty.")
    raw = markdown.encode("utf-8")
    if len(raw) > MAX_DATA_RULES_BYTES:
        raise ValueError(
            f"Data rules exceed the {MAX_DATA_RULES_BYTES}-byte limit."
        )

    path = rules_path(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup_dir = path.parent / DATA_RULES_BACKUP_DIR
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        shutil.copy2(path, backup_dir / f"DATA_RULES-{stamp}.md")
    _atomic_write(path, markdown)
    return _payload(path, markdown)


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


__all__ = [
    "DATA_RULES_BACKUP_DIR",
    "DATA_RULES_FILENAME",
    "DEFAULT_DATA_RULES",
    "MAX_DATA_RULES_BYTES",
    "default_workspace_dir",
    "read_data_rules",
    "rules_path",
    "save_data_rules",
]