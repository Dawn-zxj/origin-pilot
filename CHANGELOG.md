# Changelog

## 0.6.3

- Rename Origin COM Automation to Origin Pilot and move the repository to `Dawn-zxj/origin-pilot`.
- Keep the plugin ID, MCP server key and Python package name unchanged for existing installations.

## 0.6.2

- Place the curve behind the ring, remove both endpoint markers and slightly deepen the inner shadow.

## 0.6.1

- Update the plugin and composer icons with a double-peak plot and matching README colors.
- Render both PNG sizes from one SVG master. Runtime behavior is unchanged.

## 0.6.0

- Keep independent samples intact, handle nonuniform derivatives and reject undefined numeric results.
- Show new workbooks, fit column widths, and preserve editable data through project reopen.
- Append aligned Python results with `output_column` and use them in later analyses and plots.
- Add native box, violin and Y-error plots. Improve histogram bindings, categorical bars, legend placement, palettes and existing-layer layout.
- Detect uncached Excel formulas, read whitespace TXT snapshots and invalidate stale plans after input changes.
- Correct Origin 9.9 version ordering and distinguish catalog evidence from instance verification.
- Refresh the MCP tool list after updating. The 45 tool names are unchanged. Rebuild saved FigureSpec plans.
- See the [validation record](docs/VALIDATION-0.6.0.md) for scope and limitations.

## 0.5.1 — Git marketplace

- Add two reproducible galleries with eight Origin graphs and bilingual quick-start guides.
- Share optional scientific graph styles across direct tools and FigureSpec. Restyle existing
  layers by reference and report numeric axis readback, sampled legend placement and stage timings.
- Inspect PNG exports by strips, reuse the watermark result and report margin and contrast risks.
  Origin 2024 SVG exports support opt-in, reversible display of plain text without stray overbars.
- Clear failed worker frames on the STA and stop the exit timer before the first shutdown attempt.
- See [usage, compatibility and test notes](docs/STYLE-0.5.1.md).

## 0.5.0 — Unreleased

- Split the Origin controller into adapters for one shared STA session. Cancel stale queued
  writes, release the session on the worker, and run file parsing and SciPy outside COM calls.
- Port the [Origin 2021 compatibility patch](https://github.com/Monika-shipship/origin-com-automation/commit/9165e590bcd41d52b4f85c4d2059535bbb938b2b)
  by TIANYI WU and extend readback for worksheet patches, matrix offsets, native analysis,
  legacy project objects, graph layouts and exports.
- Resolve imported worksheet references in FigureSpec, verify saved outputs after reopening,
  and report unsupported template actions explicitly. Preserve the 45-tool MCP interface.
- Add a [local setup and verification guide](docs/REFACTOR-0.5.0.md) and an installed-server
  smoke test via the plugin's stdio transport.

## Release policy

The Git marketplace tracks `0.5.1`. The previous tagged release is `0.2.3`. Versions `0.3.0`, `0.3.1`, and `0.4.0` were local workflow
experiments that increased execution time and orchestration complexity. They are preserved in
`archive/failed-v0.3.0`, `archive/failed-v0.3.1`, and `archive/failed-v0.4.0` for historical study,
but are not releases, are not supported, and are not part of `main`.

See [Experimental Version Archive](docs/EXPERIMENTAL-VERSIONS.md) for the exact snapshots and
reasons for rejection.

## [0.2.3] - 2026-07-29

This presentation and distribution release is scoped to:

- A Plot Workspace icon for the Codex plugin interface.
- User-first bilingual English and Simplified Chinese README presentation.
- Git marketplace distribution.

Exactly 45 MCP tools, their schemas, and execution behavior remain unchanged. This release adds no
workflow, runtime, or scientific default changes. README, marketplace, and release validation
evidence will be completed separately as part of the 0.2.3 release work.

## [0.2.2] - 2026-07-28

This is a maintenance release built on the lean 0.2.1 execution path.

### Added

- Version-scoped non-editable runtime under `%LOCALAPPDATA%\OriginComAutomation\runtime\<plugin-version>`.
- Bootstrap lock and runtime metadata so concurrent launches cannot use a partial environment.
- Focused internal MCP, COM support, hashing, and runtime utility modules.

### Preserved

- Exactly 45 MCP tools, with unchanged schemas, defaults, result envelopes, error codes, and task steps.
- Direct FigureSpec execution, linked imports, Origin `F(x)` formulas, native Analysis Operations,
  ownership safeguards, recovery, non-overwrite saves, and bounded verification.

### Excluded

- No WorkflowSpec, workflow engine, planner, ledger, manifest, checkpoint, or new tool was added.

### Validation

- Unit and transport tests: see [0.2.2 validation](docs/VALIDATION-0.2.2.md).
- Real Origin tests are reported separately and are marked `未验证` when Origin is unavailable.

## [0.2.1]

- Added native Origin formulas, Analysis Operations, connectors, templates, graph preview, and recovery.
- Improved mixed-column import and write readback.
- Added owned-process tracking and poisoned-session recovery.

## [0.2.0]

- Added the initial structured Origin COM MCP surface for projects, worksheets, analyses, graphs, and exports.
- Centralized COM access on a serial STA worker and protected source projects by default.
