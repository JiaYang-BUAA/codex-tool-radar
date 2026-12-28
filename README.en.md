# Codex Tool Radar

[![Latest release](https://img.shields.io/github/v/release/JiaYang-BUAA/codex-tool-radar)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest)
[![Windows CI](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D4)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)](https://www.python.org/downloads/windows/)
[![MIT](https://img.shields.io/badge/license-MIT-2EA44F)](LICENSE)

**Find GitHub projects that fit the work you already do in Codex.**

Open Tool Radar in the Codex sidebar to see which skills, MCP servers, plugins and standalone tools could save you time. Each recommendation describes a task it can help with. Expand the card to compare it with your existing tools and check requirements and limitations.

**[Download for Windows](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)** · [Quick start](#windows-quick-start) · [Feature tour](#feature-tour) · [Updates](#update-or-uninstall) · [中文](README.md)

[![The dashboard shows a selected DuckDB card with a comparison, requirements and limitations](docs/images/radar.png)](docs/images/radar.png)

*The interface is in Chinese. Screenshots show v1.0.9 with sample data, including illustrative star counts, versions, usage and costs.*

## Windows quick start

Use a Codex desktop client that supports local MCP Apps. The ZIP installer works without Git, Node.js, PowerShell 7 or an API key.

1. Open a local session in Codex. Install [Python 3.11 or later](https://www.python.org/downloads/windows/) with the Python launcher or add Python to PATH.
2. [Download the Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip), choose **Extract All**, then run **`install.cmd`** from the extracted folder.
3. Look for **已启用** (enabled) and **快照正常** (snapshot OK). Start a new local session and pin **工具雷达** from **更多** (More) in the left sidebar.

Run `check.cmd` for a local health check. The installer looks for the bundled desktop CLI or a [Codex CLI](https://developers.openai.com/codex/cli/) on PATH that supports `codex plugin`. [Troubleshooting in Chinese](docs/USAGE.md#安装排查) · [Migration](#migrating-from-the-original-marketplace)

<details>
<summary>Prefer to ask Codex to install it? Copy this prompt.</summary>

```text
Install Tool Radar in my local Windows session.
Repository https://github.com/JiaYang-BUAA/codex-tool-radar
Check existing plugin sources, the Codex CLI and Python first to avoid duplicate installs.
Follow the README to install the latest stable Windows ZIP and run the health check.
Preserve settings and history. Leave the client running. Do not generate recommendations
or schedule recommendations or third-party update checks. Show me how to open the sidebar app.
```

</details>

> [!IMPORTANT]
> **Review data sharing before your first run.** AI analysis uses your Codex account by default. The selected model can receive filtered session titles, work topics, tool usage summaries and candidate descriptions. For sensitive work, turn off **使用 AI 分析近期工作** under **设置** first. Local rules still send search terms to GitHub. [Data and model settings](docs/USAGE.md#模型和推荐设置)

## Feature tour

[Dashboard](#dashboard) · [Workflow review](#workflow-review) · [History](#history) · [Installed tools](#installed-tools) · [Call history](#call-history) · [Settings](#settings)

### Dashboard

Imagine merging weekly CSV files from several stores, checking for duplicate orders and filling in an Excel report. The DuckDB card above explains how a single query could replace manual copying while keeping the existing report template. It also flags a detail that matters when importing order IDs with leading zeros.

- **生成推荐** looks back seven days and returns up to eight projects by default. Change the time window, project limit, model, reasoning effort or minimum stars on the dashboard. Set the star threshold to zero to remove it.
- **换一批** reuses remaining candidates for up to six hours. It checks project details online and may make another billable ranking call in AI mode.
- Select projects and choose **复制安装提示词** to copy an installation prompt. Review the repositories and permissions before sending it to Codex. Copying alone does not install anything.

### Workflow review

Select **效率诊断 → 生成诊断** to review repeated steps in up to 30 accessible sessions from the last 14 days. Suggestions depend on your recent work.

In this example, the existing spreadsheet tool keeps filling the template while a reusable query merges orders and identifies duplicates. **复制优化提示词** copies a prompt to test the change against a sample and compare order counts and sales totals.

[![Workflow review suggests a reusable query and a way to export the same report in two formats](docs/images/diagnosis.png)](docs/images/diagnosis.png)

### History

Use **推荐历史** to find a past recommendation by date, recommendation count or stars. See what is already installed, mark a project **有用** (useful) or choose **不感兴趣** (dismiss). Dismissing hides that repository and leaves similar projects eligible. You can undo it here.

[![Recommendations sorted by frequency with installed and useful labels](docs/images/history.png)](docs/images/history.png)

### Installed tools

**已安装** lists detected skills, MCP servers, plugins and supported projects with identifiable GitHub sources. Installing one skill from a collection leaves other skills in that repository eligible. **常用 Skills** shows recent usage based on the records Tool Radar can read.

Click **检查更新** (check for updates), filter by **只看更新**, select the items you want, then choose **复制更新提示词**. Checking and copying leave third-party tools untouched. After installing or removing a tool, click **重新扫描** to refresh the inventory.

[![Four available updates selected with local and upstream versions alongside recent skill usage](docs/images/installed.png)](docs/images/installed.png)

### Call history

Expand a task in **调用记录** to see each stage, model, duration and input and output tokens. Estimated API charges and the API-equivalent value of Codex usage appear separately. The latter is for comparison only. You can also inspect failures and refresh GitHub rate limits here.

[![Call history separates analysis and ranking costs and shows GitHub API limits](docs/images/calls.png)](docs/images/calls.png)

### Settings

Recommendations and workflow reviews share the main model, reasoning effort and quota source. Most edits save automatically. Use **保存** to save credentials.

| Option | Fresh installation |
| --- | --- |
| AI analysis | Uses the Codex account. Switch to separately billed OpenAI API access or turn AI off for local rules. |
| GitHub token | Optional. An existing GitHub CLI sign-in or anonymous public access also works. |
| Repeated recommendations | Smart mode favors new projects when relevance is similar. |
| Scheduled recommendations and third-party checks | Both off. Set the intervals independently. Workflow reviews always run manually. |
| Recommendation notifications | On by default on Windows. Manual and scheduled runs send a silent alert unless the active dashboard has already shown the result. |
| Tool Radar updates | Enabled on the first dashboard visit for new Windows users. Checks for stable releases every 24 hours. |

[![Settings for AI analysis, quota source, GitHub access, recurring checks and self-updates](docs/images/settings.png)](docs/images/settings.png)

[Model and privacy settings](docs/USAGE.md#模型和推荐设置) · [API connection test](docs/USAGE.md#测试-openai-api-连接) · [Scheduling](plugins/codex-tool-radar/docs/SCHEDULING.md)

## Update or uninstall

**When an update is ready, right-click 工具雷达 in the left sidebar and select 刷新.** The top-right **刷新页面** button only reloads data. When upgrading a running 1.0.0 or older session for the first time, save your work and restart the desktop client once if the old version persists.

Managed ZIP installs can update automatically when file verification passes. Other sources receive a notification. After a fresh managed installation, you may move the extracted ZIP folder. Keep Python and `CODEX_HOME/tool-radar-source` in place. [How updates and recovery work](docs/USAGE.md#工具雷达自动更新)

<details>
<summary>Manual upgrades, switching sources and removal</summary>

Before a manual update or removal, turn off both schedules and automatic version updates. Wait for autosave and any running tasks to finish. Restore your preferred schedules after upgrading.

| Source | How to update |
| --- | --- |
| Fresh ZIP installation since 0.9.6 | Extract the new ZIP and run its `update.cmd`. |
| Legacy ZIP or manually registered directory | Back up the original directory, extract the new files into it, run `update.cmd` and keep the directory in place. |
| GitHub | Use `update.cmd` or run `codex plugin marketplace upgrade jiayang-tool-radar` followed by `codex plugin add codex-tool-radar@jiayang-tool-radar`. |

Run `uninstall.cmd` to remove the standalone plugin. It preserves the source, settings and history. If Python has already been removed, confirm the task is disabled before using `codex plugin remove codex-tool-radar@jiayang-tool-radar`. Before removing a marketplace to switch sources, check its path and dependencies with `codex plugin marketplace list --json`.

</details>

<details>
<summary>Install from GitHub instead of the ZIP</summary>

Choose one installation source. Git installs require Git and Python 3.11+ on the desktop client's PATH. Run `.\install.ps1 -GitHub` from the extracted folder or use the CLI directly.

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

</details>

### Migrating from the original marketplace

Keep existing `jiayang-local` installations. For `jiayang-plugins`, record and disable scheduled checks and wait for autosave. Confirm the source and remove only the old Tool Radar plugin.

```powershell
codex plugin list --marketplace jiayang-plugins --json
codex plugin remove codex-tool-radar@jiayang-plugins
```

Follow the [Windows quick start](#windows-quick-start) with the same account and `CODEX_HOME`. Keep the `tool-radar` data directory. Check your history and preferences before restoring schedules.

## Documentation and feedback

[Usage guide in Chinese](docs/USAGE.md) · [Changelog](CHANGELOG.md) · [Development](DEVELOPMENT.md) · [Report an issue](https://github.com/JiaYang-BUAA/codex-tool-radar/issues)

An independent community project, unaffiliated with OpenAI. Tool Radar uses the [MIT License](LICENSE). Bundled third-party components retain their [original licenses](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt).
