---
name: origin-automation
description: Use when Codex needs to inspect or control OriginLab on Windows through COM, including OPJU projects, worksheets, numerical analysis, LabTalk, graph creation, or graph export.
---

# Origin Automation

Use the Origin MCP tools. Preserve the user's data, method, scan direction, row selection and requested output. Ask only about unresolved scientific choices or destructive changes. Use returned object references throughout.

## Choose a workflow

- For diagnostics, use `origin_health_check`. This inspects registration and dependencies without opening Origin. For a version-sensitive operation, check `origin_capabilities`.
- For end-to-end work, plan with `origin_plan_figure`, resolve blockers, then pass the same spec and returned digest to `origin_execute_figure`. FigureSpec owns its session. Do not start one first. For multiple independent specs use `origin_submit_batch` and check `origin_task_status` for each submitted task.
- For focused work, use `origin_start` with its hidden owned instance. Open existing OPJU files with `origin_open_project` on a working copy. Use `origin_list_objects` to resolve existing pages and bindings when needed. Use an attached session only for explicit inspection or export. Detach with `origin_shutdown`.
- For new data, profile uncertain inputs with `origin_inspect_data_source`. Import with `target_mode="new_workbook"` and `source_mode="linked"` for a refreshable connection. For an independent copy, use `source_mode="snapshot"`. FigureSpec snapshot inputs take a bare workbook name such as `Data`. Refer to that sheet as `[Data]Sheet1` in plots and analyses.

## Keep the science traceable

- Use `data_format=auto` for mixed cells. Inspect `column_profiles` and the returned `worksheet_ref`. Write rectangular blocks. Check `readback_verified` and `surrounding_readback_verified` on partial writes. Refreshing a connector can replace manual edits.
- Prefer `origin_set_column_formula` for editable `F(x)` columns. Use a separate destination sheet for materialized transformations.
- Prefer `backend="origin_native"` for a recalculating Analysis Operation. Use `backend="python"` for explicitly requested external calculations. Never silently fall back to a different backend, fit, derivative, filter, or branch. Numeric columns and row indices are zero-based. Graph layers are one-based.
- For human review, keep the new book visible inside the project and check import layout warnings. Prefer snapshot mode when the user wants to edit source cells directly or needs a whitespace TXT import. Preserve the original header and units.
- In FigureSpec, reuse a row-aligned Python result by giving the analysis an output_column label and passing that label to later steps on the same worksheet. This materializes a static result. Re-plan when the input file changes.
- For distributions, use origin_create_graph with allow_unverified=true and an explicit worksheet. Use separate Y columns for box or violin, one Y column for histogram. Use errorbar with x, y and y_error for symmetric Y errors. For existing shared-X layers use style.auto_layout=true only when the user wants the axes recomputed. For an ordered sweep choose sequential_viridis, or diverging_bias for a signed sweep centered at zero.
- For new numeric XY plots, include a single `style` in FigureSpec plots or `origin_create_graph` (under options for `origin_create_plot`). Use `paper` for manuscripts, `slides` for talks, or `compact` for small panels. Supply quantity and unit for each axis, short series_labels and an accessible palette. Respect requested limits and scale. Leave limits open for automatic XY bounds. Keep related plots on the same explicit scales when comparing amplitudes.
- Restyle existing layers on a project copy with `graph_type="existing"`, `roles={"graph":"[Graph1]1"}` and `style`. For mapped or hand-edited series set `preserve_series=true` and `legend="keep"`. Inspect `qa.previews`, warnings and the exported figure for label overlap, clipping, and unexpected lines above text. See [style examples](../../docs/STYLE-0.5.1.md).
- Bind labels with `label_column` and mapped markers with `categorical_style`. Verify dataset bindings and layout state. Use `origin_view_graph` for PNG inspection. Discover templates for new graphs. Applying OTP to an existing graph is unsupported.
- When using LabTalk, request string results through `result_string_variables`. Report failed segments and any completed changes.

## Finish and recover

- Save a separate OPJU by default. Use `origin_save_and_replace_source` only for an explicitly authorized replacement with both flags and the matching `expected_source_sha256`.
- Verify requested output paths, file formats and critical values. Reopen when persistence matters. Report `LICENSE_WATERMARK_DETECTED` files as diagnostic only.
- On `COM_TIMEOUT`, use `origin_recover_session` in the same MCP server process. A timeout leaves the effect of a write unknown. Inspect the project before deciding whether to retry.
- Finish normal focused sessions with `origin_shutdown`. Check exit confirmation for an owned instance. Never close a user's Origin instance. Report actual results, output paths, checks and any unverified items.
