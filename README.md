# 提示词工作室 · Prompt Studio

> 把散落的提示词，变成可追溯、可复用、可迁移的本地资产。

提示词工作室是一款面向个人使用的 Windows 桌面客户端，当前展示版本为 **v1.2.1**。它把提示词、版本、项目组合、图片、Mermaid 图表与 Skills 包收拢到同一个离线工作区：无需账号、无需云服务，也不调用外部模型 API。数据保存在本机，换机时通过完整备份迁移。

本仓库是经过隐私清理的**公开展示版**，不是包含个人内容的使用环境。

[![提示词工作室功能介绍封面：为 AI 产品运营打造的本地提示词管理工具](docs/showcase/功能介绍图/00-封面-提示词工作室.png)](docs/showcase/视频/提示词工作室-功能介绍.mp4)

*点击封面观看 40 秒静音功能短片（[MP4](docs/showcase/视频/提示词工作室-功能介绍.mp4) · [WebM](docs/showcase/视频/提示词工作室-功能介绍.webm)）。新版图文与视频使用实际 v1.2.1 客户端的独立虚构演示数据；[查看全部 9 张功能海报与 14 张客户端截图](docs/SHOWCASE.md)。*

> **新版图文与视频导览**：封面、功能海报、客户端截图和视频位于 [`docs/showcase/`](docs/showcase/)，集中说明见 [图文与视频展示](docs/SHOWCASE.md)。所有演示内容均为虚构，不含真实提示词或私人数据。

## 项目由来与我的职责

项目来自一个具体的工作痛点：提示词常常散落在 TXT、Markdown 和聊天记录里，时间一长，很难回答“这个项目正在用哪一版”“上次为什么改”“这一段能不能复用到别处”。我从这个真实问题出发，把它逐步收敛为一个可操作的 Windows 工具。

| 我负责 | DeepSeek Harness 协助 |
| --- | --- |
| 说明场景、约束与优先级，定义首版范围 | 梳理需求、补充方案、维护产品与设计文档 |
| 评审可点击原型，决定做什么、暂缓什么 | 制作交互原型，实现客户端、存储与界面 |
| 拿真实客户端试用，指出不顺手和不放心的地方 | 定位原因、修改实现、编写检查并打包 |
| 判断结果是否达到可用标准，推动下一轮迭代 | 整理版本差异、验收材料与交付物 |

项目的价值不只在最终界面：很多设计是在试用后改出来的。原始档案保留了需求、原型和逐版交付记录；本仓库中的案例稿把这些过程整理成了可阅读的产品复盘。

## 核心能力

- **项目与公共库分离**：公共库用于积累通用内容；项目选用公共内容时保存独立副本并记录来源，公共库后续修改不会悄悄影响项目正在使用的版本。
- **草稿与正式版本分离**：日常编辑自动保存；填写修改说明后形成带编号的正式快照，可查看历史、比较差异、恢复和导出。项目组合会固定当时选用的版本。
- **自定义分段**：任意模块都可以把正文拆成多个可命名片段，支持增删、排序、单段编辑以及完整拼接；正式版本保存整份结构，历史正文不会因结构调整而丢失。
- **长文阅读体验**：Markdown 原文、分屏与预览；离线渲染 Mermaid，支持放大及导出 PNG / SVG；支持正文图片、同步滚动、全屏专注阅读、查找和阅读位置保留。
- **Skills 包管理**：支持 ZIP、单个 Markdown / 文本文件及文件夹导入，识别多个 `SKILL.md` 候选；原始字节存储与导出，编辑保留历史，不执行包内脚本。
- **分类、搜索与筛选**：关键词、标签与分类维度可叠加；Skills 拥有独立的分类维度，支持自定义、去重校验与旧索引升级。
- **本地可靠性与迁移**：SQLite 工作区、图片独立存储、差量记录、后台准备完整 ZIP 迁移包，以及保存与退出阶段的保护。

完整功能说明见 [案例稿](docs/CASE_STUDY.md)，各版本变化见 [版本记录](CHANGELOG.md)。

## 结构示意

```mermaid
flowchart LR
    U["使用者"] --> UI["Windows 客户端<br/>WebView2 界面"]
    UI -->|本地桥接| API["Python 本地 API"]
    API --> DB[("SQLite 工作区<br/>项目 · 公共库 · 版本")]
    API --> F["图片与 Skills 文件<br/>内容校验与引用"]
    API --> Z["Markdown / PNG / SVG 导出<br/>完整 ZIP 备份与迁移"]
```

代码分成三部分：

- `desktop.py`、`storage.py`、`skill_store.py`、`asset_store.py`、`media.py` 等负责窗口运行时、本地 API、版本与存储、Skills 归档和图文导出。
- `界面原型-v2.html` 是打包进客户端的界面外壳；`desktop.js`、`sections.js`、`rich.js`、`focus.js`、`performance.js`、`skills.js` 与相应 CSS 负责各交互层。
- `tests/` 保存可在隔离临时目录运行的单元检查；`vendor/` 保存带原始许可证的离线前端依赖。

## 从源码运行

以下命令在仓库根目录的 Windows PowerShell 中执行。归档的交付环境为 Windows 11 x64、Python 3.14 与 WebView2 Runtime。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py --data-dir .\demo-data
```

`--data-dir` 让程序使用单独的演示目录，与日常个人库隔离。该目录已被 Git 忽略，请始终只用合成内容做演示、测试和截图。

运行单元检查：

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

构建 Windows 程序（可选）：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath dist --workpath build PromptStudio.spec
```

构建产物位于 `dist/PromptStudio/`，运行时需要保留整个目录。仓库不提交 `dist/`、历史发布 ZIP 或任何真实数据目录。

## 验证记录

- **v1.2.1 交付记录**：180 项检查通过，包括 81 项单元检查、40 项 Skills 页面交互检查、59 项打包程序启动与原有流程检查。来源为原项目交付验收记录，详见 [验收说明](docs/ACCEPTANCE.md)。
- **公开整理版复核**：清理示例数据后，81 项单元检查全部通过。该结果验证的是单元层行为，不代表重新执行了全部 Windows 原生场景。
- 原项目的历史性能数据来自合成压力数据与特定机器，不是所有设备上的性能承诺。

## 公开版边界

为保护个人与业务信息，本仓库只保留运行所需源码、单元检查和重新整理的展示文档，并做了必要的通用化：

- 不包含任何真实提示词、个人图片、数据库、恢复备份、日志或账号配置。
- 不包含原始需求对话、代码改动日志、原始安装包和历史截图；其中的示例内容不适合直接公开。
- 内嵌的演示项目、提示词正文、默认分类、变量示例与测试夹具均为通用合成内容；详细差异见 [公开版说明](docs/PUBLIC_EDITION.md)。
- 本项目只做过有限的本地自动化检查：当前记录覆盖 Windows 11 与 WebView2，不能视为跨平台、多人协作或云端服务。

## 文档与许可

- [产品复盘：从真实痛点到 13 个版本](docs/CASE_STUDY.md)
- [图文与视频展示：9 张功能海报、14 张客户端截图与 40 秒短片](docs/SHOWCASE.md)
- [验收范围与数据口径](docs/ACCEPTANCE.md)
- [公开版相对交付版的调整](docs/PUBLIC_EDITION.md)
- [版本记录](CHANGELOG.md)
- [第三方组件说明](THIRD_PARTY_NOTICES.md)

`vendor/` 中的第三方前端资源保留各自原始许可证。主项目代码当前未附加开源许可证，默认保留权利；公开可见不等于允许复制、修改或再分发。如计划开放复用，请由作者明确选择并添加许可证。
