# 第三方组件说明

本项目使用了以下开源组件。它们仍归各自作者所有，并按原许可证提供；原始许可文本随资源保留，不应被删除或覆盖。

## 随源码保存的离线前端资源

| 组件 | 位置 | 许可证 |
| --- | --- | --- |
| markdown-it | `vendor/markdown-it.min.js`、`vendor/markdown-it-LICENSE.txt` | MIT |
| highlight.js | `vendor/highlight.min.js`、`vendor/highlight-LICENSE.txt` | BSD 3-Clause |
| Mermaid | `vendor/mermaid.min.js`、`vendor/mermaid-LICENSE.txt` | MIT |

## Python 依赖

`requirements.txt` 与 `requirements-dev.txt` 固定了项目验证环境所用的第三方 Python 包版本，包括 pywebview、pythonnet、clr_loader、Pillow，以及开发用的 PyInstaller、requests、websocket-client。它们不以内嵌源码形式存放在本仓库；安装或再分发时请同时遵守各包自己的许可证。

## 项目自身内容

应用图标位于 `assets/`，项目界面样式与产品文档为本项目内容，不属于上述第三方组件。主项目代码当前未附加开源许可证，公开可见不代表授予复制、修改或再分发许可。
