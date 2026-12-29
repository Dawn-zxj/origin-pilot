# 0.5.1 绘图与工作流

`0.5.1+style.1` 是 Git marketplace 版本。安装步骤见[隔离安装与自检](REFACTOR-0.5.0.md#在-windows-上试用)。启动器根据插件版本选择运行环境。保留 45 个 MCP 工具，新增可选字段。使用固定 JSON Schema 摘要的客户端需要刷新工具清单。没有传入 style 的绘图请求继续使用 Origin 模板。

## 从数据到可编辑的图

可以直接向 Codex 描述需求，例如“以栅压为 X 轴，三列漏电流为 Y 轴，做一张论文用的线加散点图。保留扫描顺序，标出电压和电流单位，用不同形状区分样品。另存 OPJU、SVG 和 PNG，重开核对。”

在 `origin_plan_figure` 的 `spec.plots` 中放入下面的对象。执行时把同一份 spec 和预检返回的 digest 交给 `origin_execute_figure`。多张图共用同一输入时可放进同一个 plots 数组，只启动一次 Origin。用 `origin_task_status` 读取完成状态、耗时和质量检查。多个独立输入再用批处理。

```json
{
  "id": "main",
  "graph_type": "line_symbol",
  "roles": {"x": 0, "y": [1, 2, 3]},
  "style": {
    "theme": "paper",
    "palette": ["#185F98", "#D45432", "#07836E"],
    "x": {"title": "Gate voltage", "unit": "V", "limits": [-1.2, 4.2], "step": 1},
    "y": {"title": "Drain current", "unit": "mA", "include_zero": true},
    "frame": true,
    "series_labels": ["Control", "Coated", "Annealed"]
  }
}
```

单独调用 `origin_create_graph` 时传入顶层 style 和 roles.worksheet。使用 `origin_create_plot` 时放在 options.style 下。输入是数值型 XY 数据，当前支持 line、scatter、line_symbol、bar。标题中的单位仅用于标注，输入值须已采用该单位。示例全部使用模拟数据。

| 选项 | 行为 |
| --- | --- |
| theme | paper 用于论文，slides 加大字号与线宽，compact 适合较小的面板。可独立调整 font、tick_size、title_size、legend_size、line_width、marker_size。 |
| palette | 默认 colorblind_safe，可选 scientific_default、sequential_viridis 或自定义十六进制颜色数组。有序调色板适合按温度、剂量等排序的系列。超过可用颜色时会提示重复。 |
| x / y | scale 可选 linear、log10。未指定 limits 时按成对有效的 XY 值计算范围。ticks 为目标主刻度数，padding 是两端的相对留白。step 为主刻度间距，对数轴按指数计。柱状图默认将零纳入 Y 轴。 |
| legend | auto 为多系列估算四角遮挡，使用每条曲线至多约 500 个点，不改变原始绘图数据。可选 top_left、top_right、bottom_left、bottom_right、hide、keep。单系列可用 series_labels 显示图例。 |
| frame | true 显示上轴和右轴。配色、符号、坐标轴和文字保留为原生 Origin 对象。 |

跨图比较时使用相同的显式范围。对数轴排除非正值并报告数量，原表保持不变。指定 limits 裁掉数据时会提示。自动图例只估计点的遮挡，交付前还应检查连线、长标签和注释。

## 调整已有图

在 restyle_project 中设置 input.path 指向 OPJU，输出指定另一个路径。下面的 plot 直接使用已有图层，沿用数据绑定、图层位置、原有范围与图例。显式提供 limits、step 或 scale 才会更改已有轴的相应设置。分类颜色、误差棒或手调样式建议保留 preserve_series。逐个调整多面板图的图层。

```json
{
  "id": "revised",
  "graph_type": "existing",
  "roles": {"graph": "[Graph1]1"},
  "style": {"theme": "slides", "preserve_series": true, "legend": "keep",
            "y": {"title": "Current", "unit": "nA"}}
}
```

交互式操作可直接调用 `origin_configure_graph`，只传 options.style。数据重绑或分类标记映射单独调用。省略 existing 的 style 可只引用原图用于导出。

## 验证与兼容性

- 查看 styles 中的轴范围、主刻度间距、配色和图例位置。stage_ms 记录各执行阶段累计毫秒数。带样式的 PNG 或配置了 expected_colors 的 PNG 会生成 qa.previews，含边距、空白、低对比度和贴边提示。贴边不一定代表裁切。颜色检查按全部 PNG 汇总，不能证明颜色属于指定曲线。
- 在 Windows x64 的 OriginPro 2024 10.1.0.178 上实测。此版本在图例和标题上方可能绘制额外横线。[OriginLab FAQ-1203](https://docs.originlab.com/quick-help/line-hovering-over-texts/) 描述了相关的 Word 嵌入问题，本地还在直接导出中观察到了类似现象。
- 仅当确认文字没有数学上划线时，可在 SVG 导出项或 origin_export_graph 上显式设置 `repair_text_overlines: true`。只处理 10.1.x 新导出的 Origin SVG，匹配紧跟普通文字且满足位置、方向和线宽特征的路径。通过 `display="none"` 隐藏，保留路径并标记 `data-origin-overbar="1"`，报告命中数。复杂富文本可能漏检，有意添加的上划线也可能被误判。默认关闭。对 OPJU、PNG、PDF 和 TIFF 无此修正。水印诊断照常执行。
- 预览微基准使用 3200×2000 合成 PNG、六种预期色和预先计算的水印结果。一次本地对照从 4.46 秒降到 0.42 秒，tracemalloc 峰值从 147.5 MiB 降到 26.0 MiB。该数据只衡量检查函数，不含启动、作图和导出。
- 退出定时器触发时先停止重复调度。COM 调用异常时在原工作线程清理异常栈里的局部引用。退出未确认时仍会报告，不按 PID 强制结束会话。

## 复现实例

使用已安装的版本，在插件根目录执行。目标目录须为新目录。示例会生成合成 CSV、完整 spec.json、可编辑 OPJU、PNG、PDF 和 SVG。

```powershell
$python = powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\runtime_path.ps1 -Python
& $python -I .\examples\styled_transfer.py .\outputs\transfer-example --repair-2024-svg
```

实现参考 [Origin 图形对象](https://docs.originlab.com/labtalk/ref/graphic-objs/)、[原生绘图格式](https://docs.originlab.com/labtalk/guide/formatting-graphs/) 和 [Timer](https://docs.originlab.com/labtalk/ref/timer-cmd/)。
