# 工具雷达 · Codex Tool Radar

[![最新正式版](https://img.shields.io/github/v/release/JiaYang-BUAA/codex-tool-radar)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest)
[![Windows CI](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D4)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)](https://www.python.org/downloads/windows/)
[![MIT](https://img.shields.io/badge/license-MIT-2EA44F)](LICENSE)

[English](README.en.md) · [下载 Windows 安装包](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [版本记录](CHANGELOG.md) · [反馈问题](https://github.com/JiaYang-BUAA/codex-tool-radar/issues)

根据你最近在 Codex 里做的工作，寻找能省下时间的 GitHub 项目。在侧边栏查看项目用途和适用场景，勾选感兴趣的项目就能复制安装提示词。打开「已安装」即可查找本机工具、检查更新和复制更新提示词。

[![工具雷达工作台，使用演示数据](docs/images/radar.png)](docs/images/radar.png)

**首次生成前请确认数据范围。** 新安装默认使用 Codex 账号额度，模型会收到过滤后的会话标题、工作主题、工具摘要和候选项目信息。OpenAI API 模式单独计费。关闭 AI 分析可用本地规则筛选。两种方式都会向 GitHub 发起检索。定时推荐和第三方工具检查默认关闭。Windows 新安装默认每天检查雷达自身的版本，不使用 AI 额度。[查看数据说明](docs/USAGE.md)

**GitHub Token 选填。** 工具雷达可以复用已登录的 GitHub CLI，也支持匿名访问。在「调用记录 → GitHub API」点击「刷新额度」即可检查连接和剩余额度，不调用模型。新一轮 AI 推荐会先检查 GitHub，再开始分析。

打开「调用记录」可按额度来源和任务状态筛选，展开任务查看每次调用的模型、Token 用量和预估费用。近期失败记录也在这里。工作台保留当前任务的进度和续试入口。

在 OpenAI API 模式下，可在设置里点击「测试连接」，直接验证模型列表权限。

## 安装

### Windows 快速安装

1. **准备好桌面端和 Python。** 在支持本地 MCP Apps 的 Codex 桌面端打开一次本地会话。安装 [Python 3.11 或更高版本](https://www.python.org/downloads/windows/)，保留 Python 启动器或勾选加入 PATH。已安装的电脑可用 `py -3 --version` 或 `python --version` 检查。
2. **[下载 Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)**，右键选择「全部解压」。打开解压后的文件夹，双击 `install.cmd`。如果之前用过旧合集，请先看[迁移说明](#从原插件合集迁移)。
3. 看到「已启用」和「快照正常」后，打开新的本地会话，从左侧「更多」找到工具雷达并固定。若仍是旧页面，请保存工作后正常退出并重新打开桌面端。

安装器要求 CLI 支持 `codex plugin`，会尝试查找桌面端自带的 CLI 或 PATH 上的 [Codex CLI](https://developers.openai.com/codex/cli/)。ZIP 安装无需 Git、Node.js、PowerShell 7 或 API Key，安装自检不会注册任务或生成推荐。首次打开工作台时会为新用户配置雷达自身的版本检查。缺少依赖时会显示处理方法。

**自检**　双击 `check.cmd`。安装前检查解压文件，安装后检查已启用的插件。检查会在临时空白目录中启动 MCP 并读取页面，无需提供聊天记录。通过只表示本地启动正常，GitHub 网络、账号模型权限和桌面端入口还需分别确认。更多问题见[安装排查](docs/USAGE.md#安装排查)。

0.9.6 起，通过 `install.cmd` 全新安装的 ZIP 来源保存在 `CODEX_HOME/tool-radar-source`（通常是 `%USERPROFILE%\.codex\tool-radar-source`），启动配置绑定当前用户的 Python。安装完成后可移动解压目录。请保留已安装的 Python 和上述来源。若移除了原 Python，装好新版本后重新运行 `install.cmd`。

### 让 Codex 帮忙安装

> 请按 https://github.com/JiaYang-BUAA/codex-tool-radar 的 README，在我的 Windows 本地会话安装工具雷达。先检查是否已有其他来源，再用最新 Windows ZIP 的 install.ps1 或 install.cmd 安装并自检。保留已有设置和历史，不重启客户端，不生成推荐或开启定时任务。

### 使用 GitHub 作为插件源

已有 Git 且 `python --version` 为 3.11+ 的用户可以选择 Git 来源。此方式要求**桌面端的 PATH** 也能找到 `python.exe`。不要和 ZIP 来源同时安装。在解压目录内运行 `.\install.ps1 -GitHub` 可执行安装及自检。也可直接在终端运行以下命令。

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

## 从原插件合集迁移

使用 `jiayang-local` 的开发版可继续使用，无需迁移。若之前从 `jiayang-plugins` 安装了工具雷达，请先在旧版设置中记下并关闭两个检查周期，等待自动保存，确认没有正在执行的检查。核对来源后只移除该来源的工具雷达。

```powershell
codex plugin list --marketplace jiayang-plugins --json
codex plugin remove codex-tool-radar@jiayang-plugins
```

按上方步骤安装独立版。沿用同一 Windows 用户和 `CODEX_HOME`，保留 `tool-radar` 数据目录。确认设置、历史和版本后，按需恢复周期。旧市场里还有其他插件时请保留该市场。

## 第一次使用

1. 确认列表中 `codex-tool-radar` 的 `enabled` 为 `true`。在桌面端新开本地会话，从左侧应用栏「更多」找到工具雷达并固定。
2. 在「工作台」直接修改分析天数、推荐数量上限、模型、思考强度和最低 Star 数。默认参考近 7 天工作，最多推荐 8 项。修改会自动保存，点击「生成推荐」才会发起新一轮手动推荐。
3. 在「设置」选择额度来源、配置密钥和定时检查周期。新用户默认使用「智能」重复推荐策略，优先展示新项目。旧版已选的「不限制」等策略会保留。
4. 点击「查看详情」了解推荐理由、与现有工具的差异、接入条件和使用限制。展开时不调用模型。有剩余候选时，6 小时内可点「换一批」。它会联网核实项目，省去新一轮 GitHub 搜索，AI 模式可能再调用一次筛选模型并计费。[了解复用条件](docs/USAGE.md#换一批与候选预览)
5. 在「效率诊断」手动生成近期工作改进建议。开启 AI 会沿用工作台主模型、思考强度和额度来源，每次最多提交一次分析。关闭 AI 后使用本地规则。安装后跨会话频繁使用的工具，会提高相关方向与互补工具的推荐优先级。
6. 勾选项目并复制安装提示词，核对项目来源和权限后再发送给 Codex。复制操作不会启动安装。
7. 打开「推荐历史」，可按最近推荐时间、推荐次数或 Star 数排序。排序对全部匹配记录生效，箭头可切换方向。已识别的项目会显示「已安装」。
8. 在「已安装」查看各类工具的数量，点「刷新统计」查看近 14 天的 Skill 使用记录。可按名称、仓库或类型查找工具。点「检查更新」分批检查有可靠来源的工具，支持暂停和继续。选择「只看更新」后，勾选项目即可复制更新提示词。复制不会执行升级。安装或卸载后，重新进入该页即可刷新。

## 更新与卸载

Windows 新用户首次打开时默认启用「设置 → 工具雷达自动更新」。已有用户沿用原选择，关闭后会保留关闭状态。开启后每 24 小时检查本仓库最新正式版，受管安装会在通过校验后自动升级雷达本身。其他来源仅提示，不切换安装方式。支持热更新的版本可在空闲时切换服务，已打开的旧页面会提示右键左侧「工具雷达」，选择「刷新」。详见[自动更新范围](docs/USAGE.md#工具雷达自动更新)。

从 1.0.0 首次过渡时，已运行的旧服务需由桌面端重新连接一次。若当前版本早于 0.14.0，旧版可能因运行文件清单变化而只提示更新。请按下表使用新版安装包里的更新脚本或原插件源升级。

如已启用[定时检查](plugins/codex-tool-radar/docs/SCHEDULING.md)，先关闭两个检查周期和「工具雷达自动更新」，等自动保存完成，再手动更新或卸载。更新成功后可按需恢复周期。

| 已有来源 | 更新方式 |
| --- | --- |
| 0.9.6 起新装的 ZIP | 下载新版并完整解压，双击新版 `update.cmd` |
| 旧版 ZIP 或手动注册的本地目录 | 请先备份原目录，将新版完整解压到原目录并运行 `update.cmd`，保留该目录和 PATH 上的 Python |
| GitHub | 双击 `update.cmd`，或执行 `codex plugin marketplace upgrade jiayang-tool-radar` 后再次执行 `codex plugin add codex-tool-radar@jiayang-tool-radar` |

双击 `uninstall.cmd` 卸载独立版。安装器保留来源、用户设置和历史。若 Python 已移除，可在确认定时任务已关闭后用 `codex plugin remove codex-tool-radar@jiayang-tool-radar`。切换来源时，先核对 `codex plugin marketplace list --json` 中的路径，确认独立市场没有其他依赖后，再运行 `codex plugin marketplace remove jiayang-tool-radar` 并重新安装。

[详细功能](plugins/codex-tool-radar/README.md) · [隐私与排查](docs/USAGE.md) · [构建与测试](DEVELOPMENT.md) · [第三方声明](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

社区独立维护，与 OpenAI 无隶属关系。

## 许可证

工具雷达自有代码采用 [MIT 许可证](LICENSE)。随包分发的第三方代码沿用[各自的许可证](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)。
