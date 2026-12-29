<p align="center">
  <img src="assets/origin-automation-logo.png" width="84" alt="Origin COM Automation logo">
</p>
<h1 align="center">Origin COM Automation</h1>
<p align="center">Ask Codex to analyze your data and draw editable graphs in Origin.</p>
<p align="center">
  <a href="https://github.com/Dawn-zxj/origin-com-automation/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/Dawn-zxj/origin-com-automation?label=Latest%20Release&amp;color=1469CC"></a>
</p>
<p align="center"><strong>English</strong> | <a href="README.zh-CN.md">简体中文</a></p>

[Install](#installation) · [Examples](#examples) · [User guide](docs/USER-GUIDE.md) · [45 MCP tools](docs/TOOL-REFERENCE.md)

[![Origin plots of synthetic data. Blue calibration points and a red fit, a smoothed optical spectrum, an FFT with a 30 Hz peak, and log-scale transfer curves.](assets/gallery.png)](assets/gallery.png)

<!-- section:what-it-does -->

This local MCP plugin controls Origin through Windows COM. Import CSV, Excel or TXT, fit and smooth curves, edit existing OPJU files, and export PNG, TIFF, PDF or SVG. The workbook and graph remain linked inside the project.

> Import my CSV as an editable copy. Use A as time and B as current. Smooth B with an 11-point cubic Savitzky–Golay filter, keep both columns, plot both curves and save a new OPJU and PNG.

<!-- section:installation -->
<a id="installation"></a>
## Install

Use Windows x64 with 64-bit Python 3.11+, Codex and a registered 64-bit Origin installation. Run in PowerShell.

```powershell
codex plugin marketplace add Dawn-zxj/origin-com-automation --ref marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

Start a new Codex chat and ask it to run `origin_health_check`. For a ZIP download, use [Latest Release](https://github.com/Dawn-zxj/origin-com-automation/releases/latest).

<details>
<summary>Update an existing installation</summary>

```powershell
codex plugin marketplace upgrade origin-automation-marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

</details>

<!-- section:gallery -->
## Gallery

The first panel shows a calibration fit, smoothed spectrum, FFT and transfer curves. The second shows box plots, a histogram, a polar plot and a heatmap. Both use synthetic data and native Origin exports.

[![Four colored box plots, a particle diameter histogram, a six-lobe polar response and a two-peak intensity map.](assets/distributions.png)](assets/distributions.png)

[Reproduce the curves](examples/gallery.py) · [Reproduce the distributions](examples/distributions.py)

<!-- section:examples -->
<a id="examples"></a>
## Example prompts

### New data
> Import the Data sheet from transfer.xlsx. Keep a link to the source, plot A against time in B and export a PDF.

### Existing OPJU
> In a copy of device.opju, change Graph1 to a logarithmic Y axis. Preserve its colors and data bindings.

### Native fit
> Fit B versus A in calibration.csv using Origin linear regression. Keep automatic recalculation and verify it after reopening the project.

### Multi-series plot
> Plot B, C and D against A. Use the column names in the legend and show units on both axes. Export PNG and SVG.

<!-- section:ask-codex -->
<details>
<summary>What to include in a request</summary>

1. **Source:** the CSV, Excel, or OPJU path and whether it should stay linked.
2. **Worksheet:** the sheet name or existing Origin worksheet to use.
3. **X/Y:** the exact X and Y columns, including every Y series.
4. **Range or branch:** row limits, sweep direction, filters, or branch selection.
5. **Analysis or method:** the fit, derivative, transform, model, and critical parameters.
6. **Graph or output:** graph type, styling needs, new OPJU path, and export path/format.

</details>

<!-- section:defaults -->
## Editing and verification

Save to a new OPJU to work without overwriting the source. Use `source_mode="snapshot"` to edit imported cells, or `source_mode="linked"` for refreshable CSV and Excel data. Refreshing a link can replace manual edits. TXT requires a snapshot.

The live checks used OriginPro 2024 on Windows. Other versions may differ in templates and commands. [Validation notes](docs/VALIDATION-0.6.0.md) · [Architecture](docs/ARCHITECTURE.md)

<details>
<summary>Analysis and plotting options</summary>

Use `origin_set_column_formula` for formulas. Native linear fits use `backend="origin_native"`, `create_operation=true` and `recalculate_mode="auto"`. To reuse static Python results in later steps, set `output_column`. Use `origin_recover_session` after a COM timeout.

- Use `style.auto_layout=true` to recompute axes and legend placement on an existing layer with shared X and aligned rows. Leave it off to retain the current bounds. Use `sequential_viridis` for ordered series and `diverging_bias` for signed sweeps ordered around zero.
- For native distributions use `origin_create_graph` with `allow_unverified=true`, a worksheet role and `y` set to one column for `histogram` or a list for `box` and `violin`. Each group occupies a separate column. For symmetric Y error bars use `errorbar` with `x`, `y`, `y_error` and `worksheet`. Check the installed templates and the exported figure.

</details>

---

Independent project, not affiliated with or endorsed by OriginLab. Please back up important projects and source data, then review and validate outputs before use. [MIT License](LICENSE)
