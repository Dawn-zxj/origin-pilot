<p align="center">
  <img src="assets/origin-automation-logo.png" width="84" alt="Origin COM Automation 图标">
</p>
<h1 align="center">Origin COM Automation</h1>
<p align="center">用一句话让 Codex 处理数据、完成拟合，画出能在 Origin 里继续编辑的图。</p>
<p align="center">
  <a href="CHANGELOG.md"><img alt="Marketplace 0.5.1" src="https://img.shields.io/badge/marketplace-0.5.1-1469CC"></a>
  <a href="https://github.com/Dawn-zxj/origin-com-automation/releases/tag/v0.2.3"><img alt="Previous release v0.2.3" src="https://img.shields.io/badge/previous_release-v0.2.3-DF5B3F"></a>
  <a href="https://github.com/Dawn-zxj/origin-com-automation/actions/workflows/unit-tests.yml"><img alt="Release gates" src="https://img.shields.io/badge/release-gates-2E7D6E"></a>
  <a href="#requirements"><img alt="Windows x64" src="https://img.shields.io/badge/Windows-x64-0078D4"></a>
  <a href="#requirements"><img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB"></a>
  <a href="docs/VALIDATION-0.2.3.md"><img alt="Origin verified 2024" src="https://img.shields.io/badge/Origin_verified-2024-DF5B3F"></a>
  <a href="#installation"><img alt="Codex Plugin" src="https://img.shields.io/badge/Codex-Plugin-111111"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-2E7D6E"></a>
</p>
<p align="center"><a href="README.md">English</a> | <strong>简体中文</strong></p>

[**安装插件**](#installation) · [复现示例](#gallery) · [45 个 MCP 工具](docs/TOOL-REFERENCE.md) · [绘图样式](docs/STYLE-0.5.1.md)

[![Origin 模拟数据示例，包含线性校准、光谱平滑、FFT 频谱和对数坐标转移特性曲线](assets/gallery.zh-CN.png)](assets/gallery.zh-CN.png)

*以上图形由 Origin 根据模拟数据生成，点击可查看大图。*

<!-- section:what-it-does -->
## 它能做什么

用自然语言告诉 Codex 你想分析哪些数据、画什么图，或者怎样修改现有项目。插件通过本地 MCP 服务和 COM 控制 Windows 上的 Origin，生成**可继续编辑的 OPJU 项目**，保留工作表与图形的数据绑定，还能导出 PNG、TIFF、PDF 或 SVG。

> **可以这样说**　“打开 device.opju 的副本，保留原始数据和曲线颜色。把 Graph1 的 Y 轴改为对数坐标，放大字号用于答辩。另存项目，并给我看一张 PNG 预览。”

<a id="gallery"></a>
### 复现示例

[示例脚本](examples/gallery.py)在同一个项目中生成四张图。校准表内有可重算的 Origin 原生拟合。图中红线由 Python 后端单独做最小二乘拟合得到。平滑和 FFT 结果以静态数据列保存。

| 示例 | 可以观察到什么 |
| --- | --- |
| 线性校准 | 21 个样本，斜率约为 0.758 mV/(mg/L)，截距约为 0.745 mV |
| 吸收光谱 | 用 31 点窗口、三阶多项式做 Savitzky–Golay 平滑，与原始光谱叠加 |
| FFT 频谱 | 采样率为 512 Hz，共 512 点，最强分量位于 30 Hz，其次为 48 Hz |
| 转移特性 | 在对数电流轴上，用颜色和标记形状区分三组偏压条件 |

### 箱形图、直方图、极坐标图与热图

[![四色箱形图、双峰粒径直方图、六瓣极坐标响应与双峰强度热图](assets/distributions.zh-CN.png)](assets/distributions.zh-CN.png)

[第二组脚本](examples/distributions.py)通过插件调用 Origin 模板和 LabTalk。四组强度样本各 **80 个测量值**，可对比中位数、离散程度和离群点。**1,000 个模拟颗粒**形成双峰粒径分布。极坐标图展示六瓣方向响应，热图展示两个空间强度峰。这组示例使用本机 Origin 2024 模板，部分专业图型仍需通过 LabTalk 创建。

复现两组示例时，先克隆仓库并关闭 Origin，在仓库根目录打开 PowerShell。每次运行请选择新的输出目录。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1
$py = powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\runtime_path.ps1 -Python
& $py -I .\examples\gallery.py .\outputs\curves
& $py -I .\examples\distributions.py .\outputs\statistics
```

在 `outputs` 下打开 `curves/Gallery.opju` 和 `statistics/Distributions.opju` 即可继续编辑。图表由 Origin 导出为 SVG，[图库排版脚本](examples/render_gallery.py)只为 GitHub 展示添加标题与结果标签。

<!-- section:capabilities -->
## 主要能力

- 导入 CSV、TSV、XLS、XLSX、XLSM，或打开现有 OPJU 的受保护工作副本。
- 让导入数据继续连接源文件，也可以明确选择断开连接的 snapshot。
- 用 Origin `F(x)` 创建可编辑的计算列。
- 把已验证的 Origin 原生线性拟合保存为可重算的 Analysis Operation；其他方法只有在明确选择、
  清楚标注的兼容路线中才会运行。
- 创建和修改图形，包括数据系列、坐标轴、图例、布局和导出设置。可列出 OTP/OTPU 模板，暂不支持把模板套用到已有图形。
- 读取和修改工作表、矩阵、Image Page、Notes 和 Project Explorer 文件夹。
- 另存 OPJU，导出 PNG/TIFF/PDF/SVG，预览图形，并核验绑定关系和实际文件。

<!-- section:ask-codex -->
## 告诉 Codex 这六项信息

Codex 可以检查对象名称，但不应替你猜测关键科学选择。

1. **源数据：** CSV、Excel 或 OPJU 路径，以及是否需要保持连接。
2. **工作表：** Excel sheet 名称或要使用的 Origin 工作表。
3. **X 和 Y：** 明确指定 X 列和所有 Y 系列。
4. **范围或分支：** 行范围、扫描方向、筛选条件或正反扫分支。
5. **分析或方法：** 拟合、导数、变换、模型以及关键参数。
6. **图或输出：** 图形类型、样式要求、新 OPJU 路径和导出路径/格式。

<!-- section:examples -->
## 可直接使用的提示词

### 新数据

> 在后台使用 Origin。把 `C:\data\transfer.xlsx` 的 `Data` sheet 作为连接数据导入。
> A 列为 X，B 列为 Y，使用全部行，不做分析。创建可编辑散点图，另存项目到
> `C:\results\transfer.opju`，导出 `transfer.png`，并核验源连接、X/Y 绑定、行数、
> 项目文件和图片。

### 现有 OPJU

> 打开 `C:\data\device.opju` 的工作副本。检查实际工作表和图形名称，只把
> `TransferGraph` 的 Y 轴改为对数轴并刷新图例，保留数据源绑定，另存为
> `C:\results\device-reviewed.opju`，不要覆盖原项目。

### Origin 原生拟合

> 把 `C:\data\calibration.csv` 作为连接数据导入。在导入的工作表中使用 A 为 X、B 为 Y，
> 按现有顺序使用完整列。运行 Origin 原生线性拟合，建立可编辑且自动重算的
> Analysis Operation，绘制数据和拟合曲线，另存 OPJU，并核验 Operation 和图形绑定。

### 多系列图

> 打开 `C:\data\temperature.opju` 的工作副本。在 `[Book1]Data` 中以 A 为 X，B、C、D 为 Y。
> 创建一张多系列线点图，使用彼此清楚且易辨识的颜色、long name 图例和带单位的轴标题，不做分析。
> 导出 PDF 和 PNG，然后核验每条曲线的绑定以及两个文件。

更多请求写法和关键操作路线见[用户指南](docs/USER-GUIDE.md)。

<!-- section:installation -->
<a id="installation"></a>
## 安装

先确认满足[系统要求](#requirements)，再打开 PowerShell，从 Git marketplace 安装 **0.5.1**。

```powershell
codex plugin marketplace add Dawn-zxj/origin-com-automation --ref marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

安装后新建 Codex 任务，让新任务加载当前版本的工具和图标。

更新时，先升级 marketplace，再重新安装插件，然后新建 Codex 任务：

```powershell
codex plugin marketplace upgrade origin-automation-marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

如果需要回退到旧版，请从 [v0.2.3 release](https://github.com/Dawn-zxj/origin-com-automation/releases/tag/v0.2.3)
下载插件 ZIP，解压后运行 `scripts\bootstrap.ps1`，再在 Codex 中安装该本地插件目录。

<a id="requirements"></a>
### 系统要求

- 64 位 Windows，以及 64 位 Python 3.11 或更新版本。
- 已验证版本为 Origin 2024 (10.1.0.178)；其他兼容的 64 位 Origin COM server 可能可用，但在完成对应版本验证前
  属于版本相关能力。
- 已注册 `Origin.Application`、`Origin.ApplicationCOMSI` 或 `Origin.ApplicationSI` ProgID。
- 支持本地插件和 MCP 的 Codex。

bootstrap 会在 `%LOCALAPPDATA%\OriginComAutomation\runtime\<plugin-version>` 创建按版本隔离的
runtime，不修改系统 Python。

### 第一次使用

新建 Codex 任务，输入“用 origin_health_check 检查本机 Origin 注册和 Python 依赖，先不要启动 Origin”。通过后，选择上面一个示例，把路径、列名和输出位置换成你的实际值。需要比较多张图时，明确要求使用同一轴范围。可以指定论文、演示或紧凑主题，或直接提供十六进制颜色。

<!-- section:defaults -->
## 安全且可编辑的默认行为

- 导入默认使用 `source_mode="linked"`；只有明确需要断开连接的静态副本时才使用
  `source_mode="snapshot"`。
- 计算列使用 `origin_set_column_formula`，因此计算保留为可编辑的 Origin `F(x)` 公式。
- 已验证的原生路线默认使用 `backend="origin_native"`、`create_operation=true` 和
  `recalculate_mode="auto"`，不会静默改用粘贴 Python 结果的方式。
- 源项目受到保护：普通工作会另存 OPJU，**不会覆盖**源文件。替换源文件需要明确的双重确认、
  hash 检查、重开验证，并默认保留备份。
- 核验集中在决定性数据、绑定、Operation、保存和导出，不会在每个正常步骤后反复完整扫描。
- 不会猜测分支、范围、筛选、模型、约束、导数方法、平滑参数、单位等关键科学参数。
- 出现 `COM_TIMEOUT` 后，使用 `origin_recover_session`，再启动新的插件自有 Origin 会话。

### 如何核查和修改结果

新工作簿在项目内显示，包含长名称、单位和注释行。列宽按表头及抽样数据调整，原始表头和数值精度保留。已有工作表沿用原来的布局。要直接改动导入值，请使用 `source_mode="snapshot"`。链接表保留连接器，刷新可能覆盖手工修改。空格分隔 TXT 请用快照模式，并填写不带方括号的工作簿名。Excel 若提示公式缺失缓存，请先重算并保存。

- 在 FigureSpec 的 Python 拟合、平滑、求导、归一化或寻峰步骤中设置 `output_column="Smoothed"`，后续步骤的 Y 列或图形的 `roles.y` 即可引用这个名字。新列保留原始行位置，存放静态结果。源文件变化后需要重新生成计划。
- 已有图层共享 X 且行范围一致时，设置 `style.auto_layout=true` 可重新计算坐标范围和图例位置，默认保留原范围。有序序列可选 `sequential_viridis`，以零为中心排列的正负偏压可选 `diverging_bias`。
- 通过 `origin_create_graph` 画分布图时，指定工作表并设置 `allow_unverified=true`。直方图 `histogram` 的 `y` 填单列，箱形图 `box` 和小提琴图 `violin` 填列名列表，每组数据单独占一列。对称 Y 误差棒图用 `errorbar`，在 `roles` 里指定 `worksheet`、`x`、`y` 和 `y_error`。请核对本机模板和导出效果。
- `origin_capabilities` 的 `verified_on` 标明已测试的版本。该目录不会现场试跑，其他版本在实测前标为未验证。

<!-- section:scope-limits -->
## 已验证范围与限制

| 状态 | 含义 |
|---|---|
| 已验证 | Origin 2024 实测覆盖独立会话、本地 CSV/Excel 导入、工作表回读、Origin `F(x)`、原生线性拟合重算、保存/重开、常见项目对象、基础图形、预览和串行工作流。 |
| 版本相关 | 通用白名单 X-Function、Analysis Template、专业图形类型、部分布局/模板，以及较少使用的 Matrix/Image/Folder 操作需要能力检查；某些操作还需要明确允许。 |
| 不支持 | 需要认证的远程 Connector、把 PID 差异当作 COM 所有权证明，或只根据观察到的 PID 强制结束 Origin。 |

插件不会把“没有抛出异常”当成科学结果正确的证据。请用 `origin_capabilities` 检查当前 Origin
版本，并在 [0.2.3 验证记录](docs/VALIDATION-0.2.3.md)中查看准确证据。

Origin 2024 可能在文字上方多画横线。图库使用 SVG 导出的可选 `repair_text_overlines` 兼容模式。带有数学上划线的图请保留默认关闭状态。该选项不改变 OPJU 和原生 PNG。详见[兼容说明](docs/STYLE-0.5.1.md)。

<!-- section:troubleshooting -->
## 故障排查

- **仍显示旧图标或旧工具：** 升级 marketplace、重新安装插件并新建 Codex 任务。已有任务会保留
  启动时加载的工具 schema 和资源。
- **Origin 无法启动：** 运行 `scripts\diagnose.ps1`；确认 Python 与 Origin 均为 64 位、ProgID
  已注册，并检查是否有已运行的 Origin 或清理任务造成干扰。
- **连接数据没有刷新：** 确认源路径和 Excel sheet，再让 Codex 检查并刷新 Data Connector。
  snapshot 按设计没有 Connector。
- **超时：** 不要继续向该会话发任务。让 Codex 调用 `origin_recover_session`，再调用
  `origin_start`；修改操作不会被盲目重放。

详细说明见[用户指南](docs/USER-GUIDE.md)和[工具参考](docs/TOOL-REFERENCE.md)。

<!-- section:architecture -->
## 架构

```mermaid
flowchart LR
    Codex["Codex"] --> MCP["本地 MCP server"]
    MCP --> Controller["安全 Controller"]
    Controller --> STA["串行 STA worker"]
    STA --> Origin["Origin"]
    Origin --> Artifacts["可编辑结果与导出文件"]
    Artifacts --> Controller
    Controller --> Codex
```

全部工作都在本机完成。Codex 向本地 server 发送结构化请求；一个串行 worker 控制 Origin；
Controller 保护源项目并返回经过回读验证的结果。会话所有权、模块、runtime、错误处理和工作流详见
[架构与安全说明](docs/ARCHITECTURE.md)。

<!-- section:disclaimer -->
## 免责声明

本项目是独立开源项目，**与 OriginLab 不存在隶属、授权或背书关系**。Origin、OriginPro、
LabTalk 和 X-Function 是 OriginLab Corporation 的产品或技术名称，相关名称和商标归各自权利人所有。

本插件属于科研自动化软件，不构成科学、工程、法律、监管或商业建议。在用于论文、决策、器件制备、
测试或其他重要工作前，请务必**备份重要项目和源数据**，并人工**复核并验证输出**。用户需要自行负责
方法、范围、分支、筛选、单位、模型、约束、源数据、模板、许可证和最终解释。

本软件依据 [MIT License](LICENSE) 提供，不附带任何形式的保证。

<!-- section:references -->
## 参考资料

- [用户指南](docs/USER-GUIDE.md)
- [完整工具参考](docs/TOOL-REFERENCE.md)
- [架构与安全](docs/ARCHITECTURE.md)
- [0.2.3 验证记录](docs/VALIDATION-0.2.3.md)
- [以往验证：0.2.0](docs/VALIDATION-0.2.0.md)、[0.2.1](docs/VALIDATION-0.2.1.md)和[0.2.2](docs/VALIDATION-0.2.2.md)
- [实验版本存档](docs/EXPERIMENTAL-VERSIONS.md)
- [参考与归属](docs/REFERENCES.md)
- [MIT License](LICENSE)
