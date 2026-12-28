# 工具雷达 · Codex Tool Radar

[![最新正式版](https://img.shields.io/github/v/release/JiaYang-BUAA/codex-tool-radar)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest)
[![Windows CI](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D4)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)](https://www.python.org/downloads/windows/)
[![MIT](https://img.shields.io/badge/license-MIT-2EA44F)](LICENSE)

**根据你最近在 Codex 里做的事，推荐能省下重复操作的 GitHub 项目。**

在 Codex 左侧应用栏打开工具雷达，就能看到为近期工作挑选的 Skill、MCP 服务、插件和独立工具。每条推荐都会说明项目适合哪一步。展开详情，还能比较现有工具、查看接入条件和使用限制。

**[下载 Windows 安装包](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)**　·　[快速安装](#快速安装)　·　[功能图解](#功能图解)　·　[更新与卸载](#更新与卸载)　·　[English](README.en.md)

[![工作台里已选中 DuckDB，展开的项目详情说明如何保留 Excel 模板并减少手工拼表](docs/images/radar.png)](docs/images/radar.png)

*本页截图使用 v1.0.9 的实际界面和演示数据。项目星数、版本、用量与费用仅用于展示。*

## 快速安装

适用于支持本地 MCP Apps 的 **Windows 版 Codex 桌面端**。使用 ZIP 安装无需 Git、Node.js、PowerShell 7 或 API Key。

1. 在 Codex 打开一次本地会话。安装 [Python 3.11 或更高版本](https://www.python.org/downloads/windows/)，保留 Python 启动器或将 Python 加入 PATH。
2. [下载最新版 ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)，右键选择「全部解压」，双击解压目录中的 **`install.cmd`**。
3. 看到「已启用」和「快照正常」后，在 Codex 新开本地会话。从最左侧的 **「更多」** 找到 **「工具雷达」**，点击图钉固定。

遇到问题可双击 `check.cmd` 自检。安装器会优先查找桌面端自带的 CLI，也可以使用 PATH 中支持 `codex plugin` 的 [Codex CLI](https://developers.openai.com/codex/cli/)。[安装排查](docs/USAGE.md#安装排查) · [从旧合集迁移](#从原插件合集迁移)

<details>
<summary>让 Codex 帮你安装 · 复制这段提示词</summary>

```text
请在我的 Windows 本地会话安装工具雷达。
仓库 https://github.com/JiaYang-BUAA/codex-tool-radar
先核对现有插件来源、Codex CLI 和 Python 版本，避免重复安装。
按 README 使用最新正式版 Windows ZIP，完成安装和自检，告诉我如何从左栏打开。
保留已有设置和历史，不重启客户端，不生成推荐，不开启定时推荐或第三方工具检查。
```

</details>

> [!IMPORTANT]
> **第一次生成前，先确认数据范围。** 新安装默认使用 Codex 账号额度。开启 AI 时，所选模型会收到经过过滤的会话标题、工作主题、工具使用摘要和候选项目信息。处理敏感工作时，请先在「设置」关闭 AI 分析。使用本地规则生成推荐仍会向 GitHub 发送检索词。[查看数据与费用说明](docs/USAGE.md#模型和推荐设置)

## 功能图解

[工作台](#工作台) · [效率诊断](#效率诊断) · [推荐历史](#推荐历史) · [已安装](#已安装) · [调用记录](#调用记录) · [设置](#设置)

### 工作台

假设你每周都要合并多家门店的 CSV，核对订单号，再把结果填入 Excel 周报。开头的示例推荐了 **DuckDB**。展开「查看详情」后，可以看到哪一步适合用查询替代、哪些模板能保留，还会提醒你读入订单号时保留前导零。

- 点击 **「生成推荐」**，默认参考近 7 天，最多返回 8 个项目。可以直接调整天数、数量、模型、思考强度和最低 Star 数。最低 Star 设为 0 即不限。
- 在 6 小时内点击 **「换一批」**，可从剩余候选中继续挑选。雷达会联网核验项目，AI 模式下可能再次消耗额度。[了解复用条件](docs/USAGE.md#换一批与候选预览)
- 勾选想试的项目，点击 **「复制安装提示词」**。核对仓库和权限后，再发给 Codex。复制本身不会执行安装。

### 效率诊断

**一个项目值得装吗？先看看哪些步骤反复出现。** 点击「生成诊断」，雷达会查看近 14 天内最多 30 个可读取会话的工具使用记录。建议随工作内容变化。

下面的示例把拼表、查重和导出周报拆开。你可以沿用现有的 Excel 工具，让新查询只负责合并和查重。点击「复制优化提示词」，就能让 Codex 拿一份样本验证订单数和销售总额。

[![效率诊断给出两条周报建议，每条都列出已有工具、推荐项目、自动化步骤和验证方法](docs/images/diagnosis.png)](docs/images/diagnosis.png)

### 推荐历史

**找回上次看到的项目。** 按推荐时间、推荐次数或 Star 数排序，查看安装状态。标记「有用」可以调整后续偏好。「不感兴趣」会隐藏该仓库，其他同类项目仍可推荐，之后也可以恢复。

[![推荐历史按推荐次数降序排列，标出已安装的工具和有用反馈](docs/images/history.png)](docs/images/history.png)

### 已安装

**查找已有工具，批量准备更新。** 雷达识别本机的 Skill、MCP、插件和部分有明确 GitHub 来源的项目。安装合集里的一个 Skill，其他目录里的 Skill 仍可入选。右侧「常用 Skills」显示近期可识别的使用次数。

点击 **「检查更新」→「只看更新」→ 勾选项目 →「复制更新提示词」**。检查和复制都不会修改第三方工具。手动安装或卸载后，点击「重新扫描」即可更新清单。[识别范围与更新状态](docs/USAGE.md#已安装)

[![已安装页面筛出四项有更新的工具，显示本地和上游版本、复制更新提示词及常用 Skills](docs/images/installed.png)](docs/images/installed.png)

### 调用记录

**一次推荐花了多少额度？** 展开任务可分别查看工作分析和项目筛选的模型、耗时及输入输出 Token。页面分开统计 API 预估费用和 Codex 账号的 API 等价金额，后者只供比较。遇到限流或失败时，可查看出错阶段并刷新 GitHub 剩余额度。

[![调用记录展示 GitHub 额度，并展开一轮推荐中的两次模型调用及预估费用](docs/images/calls.png)](docs/images/calls.png)

### 设置

推荐和效率诊断共用主模型、思考强度和额度来源。普通设置自动保存，密钥需要单独点「保存」。

| 选项 | 新安装时的行为 |
| --- | --- |
| AI 分析 | 默认使用 Codex 账号。可切换到单独计费的 OpenAI API，或关闭 AI 使用本地规则 |
| GitHub Token | 选填。可复用 GitHub CLI 登录，也可匿名访问公开仓库 |
| 重复推荐 | 默认「智能」，匹配度相近时优先展示新项目 |
| 定时推荐、第三方更新检查 | 均默认关闭，可分别设置周期。效率诊断始终手动触发 |
| [推荐完成提醒](docs/USAGE.md#推荐完成提醒) | Windows 默认开启，手动或定时推荐结束后静音提醒。工作台已显示本轮结果时不重复提醒 |
| 工具雷达自动更新 | Windows 新用户首次打开工作台时默认开启，每 24 小时检查正式版 |

[![设置页展示额度来源、GitHub Token、重复推荐策略、两个检查周期和插件自动更新开关](docs/images/settings.png)](docs/images/settings.png)

[模型与隐私](docs/USAGE.md#模型和推荐设置) · [API 连接测试](docs/USAGE.md#测试-openai-api-连接) · [后台任务](plugins/codex-tool-radar/docs/SCHEDULING.md)

## 更新与卸载

**看到新版提示后，右键最左侧应用栏的「工具雷达」，选择「刷新」。** 右上角的「刷新页面」只重新读取已有数据。首次从 1.0.0 或更早版本切换时，若仍显示旧版，请保存工作后完全退出并重新打开桌面端一次。

通过受管 ZIP 安装且文件校验通过时，雷达会自动更新自身。其他来源只提示新版。使用新版安装器完成安装后，可以移动解压目录，请保留已绑定的 Python 和 `CODEX_HOME/tool-radar-source`。[自动更新范围与回滚](docs/USAGE.md#工具雷达自动更新)

<details>
<summary>手动升级、切换来源或卸载</summary>

手动操作前，关闭两个定时检查和「工具雷达自动更新」，等自动保存和在途任务完成。升级后可恢复这些选项。

| 安装来源 | 手动升级方式 |
| --- | --- |
| 0.9.6 起全新安装的 ZIP | 解压新版 ZIP，双击新版 `update.cmd` |
| 旧版 ZIP 或手动注册的目录 | 先备份原目录，将新版完整解压到原目录，运行 `update.cmd` 并保留该目录 |
| GitHub | 运行 `update.cmd`，或先执行 `codex plugin marketplace upgrade jiayang-tool-radar`，再执行 `codex plugin add codex-tool-radar@jiayang-tool-radar` |

双击 `uninstall.cmd` 卸载独立版。来源、设置和历史仍保留。若已移除 Python，确认计划任务关闭后可用 `codex plugin remove codex-tool-radar@jiayang-tool-radar`。切换来源前，用 `codex plugin marketplace list --json` 核实路径和依赖，再按需移除独立市场。

</details>

<details>
<summary>使用 GitHub 作为插件源</summary>

仅选择一种来源。Git 方式要求已安装 Git，且桌面端的 PATH 能找到 Python 3.11+ 的 `python.exe`。可在解压目录运行 `.\install.ps1 -GitHub`，或直接使用 CLI。

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

</details>

### 从原插件合集迁移

`jiayang-local` 用户可保留现有安装。使用 `jiayang-plugins` 旧合集时，记下并关闭原来的定时检查，等待自动保存。核对来源后只移除工具雷达，保留市场内其他插件。

```powershell
codex plugin list --marketplace jiayang-plugins --json
codex plugin remove codex-tool-radar@jiayang-plugins
```

用同一 Windows 用户和 `CODEX_HOME` 按[快速安装](#快速安装)重装，保留 `tool-radar` 数据目录。确认历史和设置后再恢复定时检查。

## 文档与反馈

[完整使用说明](docs/USAGE.md) · [版本记录](CHANGELOG.md) · [构建与测试](DEVELOPMENT.md) · [报告问题](https://github.com/JiaYang-BUAA/codex-tool-radar/issues)

工具雷达由社区独立维护，与 OpenAI 无隶属关系。自有代码采用 [MIT 许可证](LICENSE)，随包分发的第三方代码沿用[各自的许可证](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)。
