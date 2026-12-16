# 工具雷达 · Codex Tool Radar

[English](README.en.md) · [下载 Windows 安装包](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [版本记录](CHANGELOG.md) · [反馈问题](https://github.com/JiaYang-BUAA/codex-tool-radar/issues)

根据你最近在 Codex 里做的工作，寻找能省下时间的 GitHub 项目。在侧边栏查看项目用途和适用场景，勾选感兴趣的项目就能复制安装提示词。还可以查看常用 Skill，检查 Skill、MCP 和插件的上游变化。

[![工具雷达工作台，使用演示数据](docs/images/radar.png)](docs/images/radar.png)

**首次生成前请确认数据范围。** 新安装默认使用 Codex 账号额度，模型会收到过滤后的会话标题、工作主题、工具摘要和候选项目信息。OpenAI API 模式单独计费。关闭 AI 分析可用本地规则筛选。两种方式都会向 GitHub 发起检索。定时推荐和定时更新检查默认关闭。[查看数据说明](docs/USAGE.md)

## 安装

适用于 Windows 本地会话。需要支持 MCP Apps 的桌面客户端、支持 `codex plugin` 的 [Codex CLI](https://developers.openai.com/codex/cli/) 和 [Python 3.11+](https://www.python.org/downloads/windows/)。在新终端运行 `python --version` 检查版本。已安装旧版请先看[迁移说明](#从原插件合集迁移)。

**让 Codex 安装**　复制下面这段话到本机会话。

> 请按 https://github.com/JiaYang-BUAA/codex-tool-radar 的 README 安装工具雷达。先检查环境和已有来源，避免重复安装。使用 GitHub 插件源 jiayang-tool-radar，核对版本和启用状态。保留已有设置与历史，不重启活动会话，不生成推荐或开启定时任务。

**用 GitHub 安装**　安装 Git 后在 PowerShell 中运行。

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

**用 ZIP 安装**　将 [Windows 安装包](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest) 完整解压到固定目录，保留隐藏文件。在 `install.ps1` 所在目录用 [PowerShell 7](https://github.com/PowerShell/PowerShell/releases/latest) 运行 `pwsh -NoProfile -File .\install.ps1`。本地安装后需保留此目录。如需由脚本检查环境后使用 GitHub 来源，首次运行可加 `-GitHub`。同一时间只使用一种来源。

## 从原插件合集迁移

使用 `jiayang-local` 的开发版可继续使用，无需迁移。若之前从 `jiayang-plugins` 安装了工具雷达，请先在旧版设置中记下并关闭两个检查周期，等待自动保存，确认没有正在执行的检查。核对来源后只移除该来源的工具雷达。

```powershell
codex plugin list --marketplace jiayang-plugins --json
codex plugin remove codex-tool-radar@jiayang-plugins
```

按上方步骤安装独立版。沿用同一 Windows 用户和 `CODEX_HOME`，保留 `tool-radar` 数据目录。确认设置、历史和版本后，按需恢复周期。旧市场里还有其他插件时请保留该市场。

## 第一次使用

1. 确认列表中 `codex-tool-radar` 的 `enabled` 为 `true`。在桌面端新开本地会话，从左侧应用栏「更多」找到工具雷达并固定。
2. 点「刷新统计」查看近 14 天可识别的 Skill 读取记录。「检查更新」只查询上游，不自动替换文件。
3. 确认设置后点「生成推荐」。默认参考近 7 天工作，最多推荐 8 项，可调整时间、数量、最低 Star 数和重复间隔。「刷新页面」只重读本机结果。
4. 勾选项目并复制安装提示词，核对项目来源和权限后再发送给 Codex。复制操作不会启动安装。

## 更新与卸载

| 操作 | 命令 |
| --- | --- |
| 更新 Git 来源 | `codex plugin marketplace upgrade jiayang-tool-radar` |
| 更新 ZIP 来源 | 覆盖解压到原目录，再运行 `pwsh -NoProfile -File .\update.ps1` |
| 卸载 | `codex plugin remove codex-tool-radar@jiayang-tool-radar` 或 `pwsh -NoProfile -File .\uninstall.ps1` |

如果使用[定时检查](plugins/codex-tool-radar/docs/SCHEDULING.md)，更新或卸载前请关闭两个周期并等待自动保存。更新后可恢复原周期。卸载保留本机设置与历史。

[详细功能](plugins/codex-tool-radar/README.md) · [隐私与排查](docs/USAGE.md) · [构建与测试](DEVELOPMENT.md) · [第三方声明](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

社区独立维护，与 OpenAI 无隶属关系。
