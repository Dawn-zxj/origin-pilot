# Origin COM Automation 0.5.0 本地预览版

插件版本为 `0.5.0+refactor.1`，Python 包版本为 `0.5.0`。基线是公开稳定版 0.2.3 的提交 `9b7a357`。
0.3 和 0.4 系列曾用于本地实验，预览版使用独立的版本目录。公开发布链接仍指向 0.2.3。

## 在 Windows 上试用

需要 64 位 Python 3.11 或更新版本，以及已能正常启动、注册 COM 的 64 位 Origin。
解压插件 ZIP，在含有 `.mcp.json`、`.codex-plugin` 和 `scripts` 的目录打开 PowerShell。
首次安装会从 Python 包索引下载依赖。下列命令会在当前用户的本地应用数据目录中创建独立运行环境。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\diagnose.ps1
$python = powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\runtime_path.ps1 -Python
& $python -I .\scripts\verify_runtime.py
```

检查输出中的 `healthy`、Origin 版本、Python 路径和工具数。通过后，在 Codex 中选择这个解压目录作为本地插件。
使用同名插件时只启用一个版本。需要切回稳定版时，在 Codex 中重新选择原插件。安装 Python wheel 只提供后端，Codex 还需要 ZIP 内的清单、启动脚本和 Skill。

### 实机自检

如果已经打开 Origin，先保存工作并自行正常退出。运行下面的命令会启动一个独立的隐藏实例，
在临时目录生成四行 CSV，通过 MCP 规划并执行原生线性拟合、散点图、OPJU 保存、PNG 导出和重开核验。
自检结束时会检查 Origin 进程数，临时产物随测试清理。

```powershell
& $python -I .\scripts\verify_runtime.py --live
```

## 关键改动

| 场景 | 本版行为 |
| --- | --- |
| 局部写入可能清空列尾 | 先读受影响的已有列，合并指定区域并回读。快照不完整时在写入前返回错误。保留文本编号的前导零，区分极小电流与零。 |
| 矩阵偏移或维度不符 | 兼容忽略范围参数的接口，核对写入偏移和区域外数据。处理图像时从图像层读取像素尺寸。 |
| 原生拟合和变换 | 把数字列号转换为 Origin 列引用，使用导入后实际返回的表名，检查目标列的数据类型、标签和长度。 |
| 图层操作返回成功却未生效 | 按布局操作核对图层、页面、位置或关联。跨图插图若复制出空层，使用原始 X/Y 数据范围重建并核对绘图类型。 |
| 导出和批处理 | 先检查暂存文件的格式和水印特征，报告失败项与取消状态，并在执行前检查输出重名。 |
| 超时与退出 | COM 由一个 STA 线程串行执行。表格解析、文件哈希和 SciPy 计算移出 COM 调用。取消排队超时的写入，已进入 COM 的调用无法强制中止。 |

对外保留 45 个 MCP 工具和原有调用方式。控制器按职责拆分，移除了重复的会话检查和 Skill 中固定的工具调用次数要求。
保留工作副本、只读附加、原文件核验和独立实例退出检查。详见[架构](ARCHITECTURE.md)与[工具参考](TOOL-REFERENCE.md)。

## Origin 2021 兼容性

[Issue #1](https://github.com/Dawn-zxj/origin-com-automation/issues/1) 的报告人 Monika-shipship 提供了复现步骤和实机数据。
本版移植了 TIANYI WU 发布的 [MIT 补丁 9165e59](https://github.com/Monika-shipship/origin-com-automation/commit/9165e590bcd41d52b4f85c4d2059535bbb938b2b)，
并扩展了部分写入、Notes、项目目录、矩阵、原生分析、图层和导出的核验。
报告人给出的 41/41 来自其补丁在 OriginPro 2021 9.8.0.200 上的测试。当前预览版仍需在该版本独立复测。

- 低于 9.85 的版本禁用 Image Page 与 SVG 导出。可以改用矩阵或 PNG 导出。
- 支持查找 OTP/OTPU 文件。对已有图套用 OTP 目前返回不支持。跨图插图的 DataRange 回退限于绘图类型 200–203，可能需要重新设置自定义样式。
- 位图水印检测依赖颜色和重复图案，PDF 和 SVG 依赖可提取的文本。可能误报或漏报，交付前应查看实际导出图。

## 本地验证记录

2026-12-29，Windows x64，Origin 10.1.0.178，Python 3.13.2，pywin32 312，MCP 1.28.1。

- 361 项单元和接口测试通过。Ruff、mypy、插件结构检查和发布文件审计通过。wheel 在隔离环境安装后，69 个 Python 和 JSON 文件与源码一致。
- 八项通用实机测试通过，覆盖图层和预览、原生拟合重算、Excel 区域和表头、链接与公式、矩阵和项目对象、兼容流程、项目保存以及双任务批处理。
- WSe₂ 回归使用单表 OPJU 的临时副本，核对 26 行 13 列的混合数据、分类、坐标轴、图例、标记颜色与重开后的导出图。原文件哈希未变。个人项目及测试产物不随包分发。
- 隔离运行环境通过依赖检查。经 `.mcp.json` 启动后列出 45 个工具，四行样本完成从规划到重开及退出的全流程。
- 部分实机测试在释放 COM 时出现 Windows RPC `0x800706BE` 诊断，测试进程正常结束。若再次出现，请一并查看退出结果和进程检查。MCP 依赖还会提示 Pydantic 的 `lifespan` 前向引用警告。

### Issue #1 回归测试索引

| 报告中的问题 | 对应测试 |
| --- | --- |
| 1–3 局部写入、文本变换、矩阵 | [对象读写](../tests/unit/test_object_controllers.py) · [快照导入](../tests/unit/test_data_integrity_recovery.py) |
| 4–5 数字列号、SciPy 超时 | [原生与 Python 分析](../tests/unit/test_native_operations.py) · [线程生命周期](../tests/unit/test_worker.py) |
| 6 图层命令 | [布局与插图](../tests/unit/test_graph_layouts.py) · [实机图形工作流](../tests/smoke/test_live_graph_workflows.py) |
| 7 导入后的工作表引用 | [FigureSpec 预检与执行](../tests/unit/test_figurespec.py) |
| 8 Notes 和文件夹 | [项目对象](../tests/unit/test_project_objects.py) |
| 9–10 版本限制和水印 | [能力表](../tests/unit/test_capabilities.py) · [图形兼容性](../tests/unit/test_graph_compatibility.py) |

### 开发者复测

```powershell
python -m venv .venv
$dev = ".\.venv\Scripts\python.exe"
& $dev -m pip install -e ".[test]"
& $dev -m pytest tests/unit -q
& $dev -m ruff check .
& $dev -m mypy
& $dev scripts/validate_distribution.py .
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\smoke_test.ps1 -Live
```

最后一条命令会启动 Origin。可选的 WSe₂ 测试仅在环境变量 `ORIGIN_FEEDBACK_PROJECT` 指向对应的单表样本时运行，其他用户可以直接运行八项通用测试。
