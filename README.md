# 阅卷工作台 · 独立复刻版

> 2026-11-24：已按确认的[自有产品设计](docs/superpowers/specs/2026-11-24-online-licensing-design.md)新增独立联网授权服务、卖家后台及买家激活集成。本机交付在 `delivery/commercial-local/`；[使用说明](docs/commercial/使用说明.md)、[部署说明](docs/commercial/部署说明.md)、[验收报告](docs/commercial/验收报告.md)、[功能差异](docs/commercial/功能对照.md)区分本机已验证范围和未完成事项。三档软件使用费为月卡15元、半年卡70元、永久120元，买家自备模型 Key。自有客户端尚未完成原版全功能/UI对齐或生产平台验收，原样运行包不能充当新的自有产品。

> 2026-11-23 更新：用户已明确选择“保留原字节码与资源的运行包还原”。最终 1:1 交付位于 [原版运行包还原](restored/秒阅AI阅卷V2.11-原版运行包/还原说明.txt)，其 exe 与用户原文件逐字节相同；[Craft 官方工具审核报告](analysis/strict-audit/Craft-运行包还原审核.html)记录证据。下文描述的是此前独立编写的首版，已确认不符合完全 1:1，保留作历史参考。

基于用户提供的“秒阅AI阅卷V2.11.exe”静态分析，独立编写的 Windows 桌面阅卷工具。REA 6.10.1 已安装并完成 Codex 注册。完整流程、证据 ID 和未知项见 [软件流程拆解](analysis/软件流程拆解.md)。

## 启动

双击 `dist/阅卷工作台.exe` 可独立启动，无需另装 Python。源码也可以双击 `launch.pyw`，或在项目目录执行：

```powershell
.\.venv\Scripts\python.exe -m replica.app
```

首次使用顺序：AI设置 → 改卷参数 → 评分标准 → 试评 → 核对结果。配置自己的 OpenAI 兼容服务地址、可用模型 ID 和 API Key；图片识别需要模型支持视觉输入。联网模型调用可能产生所选服务商的费用。

图片可批量导入；屏幕模式先标记答题区域、分数位置和提交位置，勾选平台填分开关，再确认连续份数。连续模式会最小化工作台，全局按 F8 停止。模型返回后重新核对画面身份，先保存记录再提交，并等待页面变化；页面变化不等同于服务器确认收分。每个平台需要单独实测。

## 数据与验证

应用使用单独的数据目录保存配置及批改记录，界面显示具体路径。API Key 通过 Windows DPAPI 保护，API 不会在空配置时自动调用。设置满分与打分步长后，模型输出须通过分数校验。批量处理遇到错误会明确显示。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m replica.app --smoke
```

单元测试与 UI 启动检查只验证本实现；不能证明原版与复刻运行等价。真实模型准确性、线上平台兼容性、原版多框分值、复杂作文规则、Word 公式导出及全部快捷键仍需要分别验证或补齐。

平台辅助采用用户手动标记的区域和坐标。确认目标界面、缩放和分数后再操作；坐标不随第三方网页布局自动更新。首次使用请在演练页面逐份核对。

本轮实测：31 项自动化测试通过；源码五页和记录窗口启动检查通过；打包后的 exe 隔离启动检查退出码为 0。连续截图采用模拟截图/输入测试，尚未对真实阅卷平台执行自动提交。“保存为范例”目前只保存标记，不会自动改变后续评分规则。

## 重新执行 REA

```powershell
& 'C:\Users\admin\.local\share\rea-runtime\node_modules\node\bin\node.exe' 'C:\Users\admin\.local\share\rea-runtime\node_modules\rea-agents\scripts\rea.mjs' doctor --client codex --skill --json
python tools/rea_analysis.py
```

完整静态证据保存在 `analysis`；生成目录与证据文件默认不提交到 Git。原版 exe 保持在用户提供的位置。
