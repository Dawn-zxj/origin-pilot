<p align="center">
  <img src="assets/origin-automation-logo.png" width="84" alt="Origin COM Automation 图标">
</p>
<h1 align="center">Origin COM Automation</h1>
<p align="center">用自然语言让 Codex 调用 Origin 分析数据，生成可编辑的图表和项目。</p>
<p align="center">
  <a href="https://github.com/Dawn-zxj/origin-com-automation/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/Dawn-zxj/origin-com-automation?label=Latest%20Release&amp;color=1469CC"></a>
</p>
<p align="center"><a href="README.md">English</a> | <strong>简体中文</strong></p>

[安装](#installation) · [使用示例](#examples) · [用户指南](docs/USER-GUIDE.md) · [45 个 MCP 工具](docs/TOOL-REFERENCE.md)

[![Origin 模拟数据示例，包含线性校准、光谱平滑、FFT 频谱和对数坐标转移特性曲线](assets/gallery.zh-CN.png)](assets/gallery.zh-CN.png)

<!-- section:what-it-does -->

插件通过本地 MCP 服务调用 Windows 上的 Origin。可以导入 CSV、Excel 或 TXT，拟合和平滑曲线，修改已有 OPJU，导出 PNG、TIFF、PDF 或 SVG。项目里的图形保留与工作表的关联。

> 把这份 CSV 导入为可编辑副本。A 列是时间，B 列是电流。用 11 点三阶 Savitzky–Golay 平滑 B 列，把结果写到新列。原始曲线和平滑曲线画在同一张图里，另存 OPJU 和 PNG。

<!-- section:installation -->
<a id="installation"></a>
## 安装

需要 64 位 Windows、64 位 Python 3.11 或更高版本、Codex，以及已注册 COM 的 64 位 Origin。在 PowerShell 中运行以下两行。

```powershell
codex plugin marketplace add Dawn-zxj/origin-com-automation --ref marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

新建 Codex 对话，输入“用 `origin_health_check` 检查 Origin 环境”。需要 ZIP 时请从 [Latest Release](https://github.com/Dawn-zxj/origin-com-automation/releases/latest) 下载。

<details>
<summary>更新已安装的插件</summary>

```powershell
codex plugin marketplace upgrade origin-automation-marketplace
codex plugin add origin-com-automation@origin-automation-marketplace
```

</details>

<!-- section:gallery -->
## 绘图示例

上图展示校准拟合、光谱平滑、FFT 和转移特性曲线。下图展示箱形图、直方图、极坐标图和热图。两组示例均用模拟数据，在 Origin 中绘制并导出。

[![四色箱形图、双峰粒径直方图、六瓣极坐标响应与双峰强度热图](assets/distributions.zh-CN.png)](assets/distributions.zh-CN.png)

[复现曲线图](examples/gallery.py) · [复现统计图](examples/distributions.py)

<!-- section:examples -->
<a id="examples"></a>
## 使用示例

### 新数据
> 导入 transfer.xlsx 的 Data 工作表，保留源文件链接。以 B 列时间为横轴、A 列为纵轴，画散点图并导出 PDF。

### 现有 OPJU
> 复制 device.opju，把 Graph1 的纵轴改成对数轴，保留原配色和数据绑定。

### 原生拟合
> 对 calibration.csv 的 A、B 列做 Origin 原生线性拟合，A 为自变量。保留自动重算，重开项目后核验。

### 多曲线图
> 用 A 列作横轴，B、C、D 作纵轴。图例用列长名称，坐标轴标明单位，导出 PNG 和 SVG。

<!-- section:ask-codex -->
<details>
<summary>描述任务时可以补充哪些信息</summary>

1. **源数据：** CSV、Excel 或 OPJU 路径，以及是否需要保持连接。
2. **工作表：** Excel sheet 名称或要使用的 Origin 工作表。
3. **X 和 Y：** 明确指定 X 列和所有 Y 系列。
4. **范围或分支：** 行范围、扫描方向、筛选条件或正反扫分支。
5. **分析或方法：** 拟合、导数、变换、模型以及关键参数。
6. **图或输出：** 图形类型、样式要求、新 OPJU 路径和导出路径/格式。

</details>

<!-- section:defaults -->
## 编辑与核查

插件默认另存 OPJU。需要直接修改导入值时选 `source_mode="snapshot"`，需要刷新 CSV 或 Excel 时选 `source_mode="linked"`。刷新链接可能覆盖手工修改。TXT 使用快照模式。

实机验证环境为 Windows 上的 OriginPro 2024。其他版本的模板和命令可能有差异。[验证记录](docs/VALIDATION-0.6.0.md) · [技术架构](docs/ARCHITECTURE.md)

<details>
<summary>分析与绘图参数</summary>

公式列使用 `origin_set_column_formula`。原生线性拟合使用 `backend="origin_native"`、`create_operation=true` 和 `recalculate_mode="auto"`。若要在后续步骤引用 Python 的静态计算结果，指定 `output_column`。COM 超时后可用 `origin_recover_session` 恢复会话。

- 已有图层共享 X 且行范围一致时，设置 `style.auto_layout=true` 可重新计算坐标范围和图例位置，默认保留原范围。有序序列可选 `sequential_viridis`，以零为中心排列的正负偏压可选 `diverging_bias`。
- 通过 `origin_create_graph` 画分布图时，指定工作表并设置 `allow_unverified=true`。直方图 `histogram` 的 `y` 填单列，箱形图 `box` 和小提琴图 `violin` 填列名列表，每组数据单独占一列。对称 Y 误差棒图用 `errorbar`，在 `roles` 里指定 `worksheet`、`x`、`y` 和 `y_error`。请核对本机模板和导出效果。

</details>

---

本项目与 OriginLab 不存在隶属、授权或背书关系。请备份重要项目和源数据，并在使用前复核并验证输出。 [MIT License](LICENSE)
