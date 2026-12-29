# Origin COM Automation 0.6.0

The live check used Windows x64, OriginPro 2024 10.1.0.178 and Python 3.13. Other Origin builds have no live certification for this release. The 9.8, 9.85 and 9.9 version tests exercise feature gates only.

The [review smoke test](../tests/smoke/test_live_review.py) uses synthetic data in a new background session. It checks snapshot import, smoothed and derivative columns, row alignment, save and reopen, workbook visibility and width, preservation of a small current, graph layout, project-relative linked import, four specialty exports and a partial worksheet edit. The [review checklist](IMPROVEMENTS.md) records additional checks and limitations.

For a runtime check run `python scripts/verify_runtime.py` with the project's test dependencies. Add `--live` for a temporary end-to-end job with no other Origin instance running.

## 中文

实机环境为 Windows x64、OriginPro 2024 10.1.0.178 和 Python 3.13。其他版本的判断逻辑经过单元测试，尚缺本版的多版本实机证据。

新增实机测试使用独立会话和合成数据，检查快照导入、平滑与求导结果对齐、保存重开、表格可见性和列宽、小电流精度、图形排版、相对路径链接、四种特殊图形导出和局部编辑。详见[核查清单](IMPROVEMENTS.md)。
