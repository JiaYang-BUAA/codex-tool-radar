# 工具雷达 · Codex Tool Radar

[English](README.en.md) · [下载 Windows 安装包](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [版本记录](CHANGELOG.md) · [反馈问题](https://github.com/JiaYang-BUAA/codex-tool-radar/issues)

根据你最近在 Codex 里做的工作，寻找能省下时间的 GitHub 项目。在侧边栏查看项目用途和适用场景，勾选感兴趣的项目就能复制安装提示词。还可以查看常用 Skill，检查 Skill、MCP 和插件的上游变化。

[![工具雷达工作台，使用演示数据](docs/images/radar.png)](docs/images/radar.png)

**首次生成前请确认数据范围。** 新安装默认使用 Codex 账号额度，模型会收到过滤后的会话标题、工作主题、工具摘要和候选项目信息。OpenAI API 模式单独计费。关闭 AI 分析可用本地规则筛选。两种方式都会向 GitHub 发起检索。定时推荐和定时更新检查默认关闭。[查看数据说明](docs/USAGE.md)

**GitHub Token 选填。** 工具雷达可以复用已登录的 GitHub CLI，也支持匿名访问。在「调用记录 → GitHub API」点击「刷新额度」即可检查连接和剩余额度，不调用模型。新一轮 AI 推荐会先检查 GitHub，再开始分析。

打开「调用记录」可按额度来源和任务状态筛选，展开任务查看每次调用的模型、Token 用量和预估费用。近期失败记录也在这里。工作台保留当前任务的进度和续试入口。

在 OpenAI API 模式下，可在设置里点击「测试连接」，直接验证模型列表权限。

## 安装

### Windows 快速安装

1. **准备好桌面端和 Python。** 在支持本地 MCP Apps 的 Codex 桌面端打开一次本地会话。安装 [Python 3.11 或更高版本](https://www.python.org/downloads/windows/)，保留 Python 启动器或勾选加入 PATH。已安装的电脑可用 `py -3 --version` 或 `python --version` 检查。
2. **[下载 Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)**，右键选择「全部解压」。打开解压后的文件夹，双击 `install.cmd`。如果之前用过旧合集，请先看[迁移说明](#从原插件合集迁移)。
3. 看到「已启用」和「快照正常」后，打开新的本地会话，从左侧「更多」找到工具雷达并固定。若仍是旧页面，请保存工作后正常退出并重新打开桌面端。

安装器要求 CLI 支持 `codex plugin`，会尝试查找桌面端自带的 CLI 或 PATH 上的 [Codex CLI](https://developers.openai.com/codex/cli/)。ZIP 安装无需 Git、Node.js、PowerShell 7 或 API Key，也不会自动开启定时任务或生成推荐。缺少依赖时会显示处理方法。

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
2. 点「刷新统计」查看近 14 天可识别的 Skill 读取记录。「检查更新」只查询上游，不自动替换文件。
3. 确认设置后点「生成推荐」。默认参考近 7 天工作，最多推荐 8 项，可调整时间、数量、最低 Star 数和重复间隔。「刷新页面」只重读本机结果。
4. 勾选项目并复制安装提示词，核对项目来源和权限后再发送给 Codex。复制操作不会启动安装。

## 更新与卸载

如已启用[定时检查](plugins/codex-tool-radar/docs/SCHEDULING.md)，先在设置中关闭两个周期，等自动保存完成，再更新或卸载。更新成功后可按需恢复周期。

| 已有来源 | 更新方式 |
| --- | --- |
| 0.9.6 起新装的 ZIP | 下载新版并完整解压，双击新版 `update.cmd` |
| 旧版 ZIP 或手动注册的本地目录 | 请先备份原目录，将新版完整解压到原目录并运行 `update.cmd`，保留该目录和 PATH 上的 Python |
| GitHub | 双击 `update.cmd`，或执行 `codex plugin marketplace upgrade jiayang-tool-radar` 后再次执行 `codex plugin add codex-tool-radar@jiayang-tool-radar` |

双击 `uninstall.cmd` 卸载独立版。安装器保留来源、用户设置和历史。若 Python 已移除，可在确认定时任务已关闭后用 `codex plugin remove codex-tool-radar@jiayang-tool-radar`。切换来源时，先核对 `codex plugin marketplace list --json` 中的路径，确认独立市场没有其他依赖后，再运行 `codex plugin marketplace remove jiayang-tool-radar` 并重新安装。

[详细功能](plugins/codex-tool-radar/README.md) · [隐私与排查](docs/USAGE.md) · [构建与测试](DEVELOPMENT.md) · [第三方声明](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

社区独立维护，与 OpenAI 无隶属关系。
