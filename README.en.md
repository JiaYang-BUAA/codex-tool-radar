# Codex Tool Radar

[![Latest release](https://img.shields.io/github/v/release/JiaYang-BUAA/codex-tool-radar)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest)
[![Windows CI](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JiaYang-BUAA/codex-tool-radar/actions/workflows/ci.yml)
[![Windows](https://img.shields.io/badge/platform-Windows-0078D4)](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)](https://www.python.org/downloads/windows/)
[![MIT](https://img.shields.io/badge/license-MIT-2EA44F)](LICENSE)

[中文](README.md) · [Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [Releases](https://github.com/JiaYang-BUAA/codex-tool-radar/releases)

Discover GitHub projects based on recent Codex work. Review suggestions, copy an installation prompt for selected repositories, see which skills you use and check upstream changes. The interface is in Chinese.

Edit the lookback period, project limit, model, reasoning effort and minimum Star count directly on **工作台**. Changes save automatically. The Star filter applies immediately to the displayed results. Each project shows how many times it has been recommended, just below its Star count. Changing these controls does not start a new recommendation run.

New installs use **智能** (smart repeats). When matches are comparable, Tool Radar aims for about 70% first-time recommendations. A newer push, a different need or a **有用** (useful) vote can bring a project back. Existing preferences, including **不限制** (unrestricted), are preserved.

Open **查看详情** for a workflow comparison, setup requirements and limitations where available. Expanding a card makes no model call. **换一批** reuses candidates for up to six hours without a new repository search. It still checks GitHub metadata and files. AI mode may use one more billable ranking call. Generate a fresh list after changing the work window or analysis settings. Windows protects the candidate queue with per-user DPAPI. Exact ranking inputs can reuse a decision for one hour. Previews do not count as recommendations.

The **效率诊断** tab reviews repeated work across up to 30 conversations from the last 14 days. A manual review uses the same main model, reasoning effort and quota source as recommendations. The separate search planning model does not apply. With sufficient activity it makes at most one model request using filtered session titles, tool-use summaries, tool names and selected previous candidate descriptions. In local rules mode no model is called. Each review offers up to four suggestions and copyable trial prompts. Refreshing local statistics or opening the tab never starts a model request. Tool Radar favors related and complementary tools after at least three successful uses of an identified installation across two or more sessions. When no reliable installation or presence date is available, tracking starts at first observation.

The **已安装** tab shows recent skill usage and tool counts. It lists enabled skills, plugins and MCP servers, plus some npm, pip, pipx, uv, Git, WinGet and desktop tools with verifiable GitHub origins. Search by name or repository, filter by type and copy an update prompt. Matching uses repository and tool directory, so installing one skill leaves its siblings eligible. The inventory refreshes on entry. Manual checks run in batches and can resume within 24 hours. Scheduled checks cover up to four eligible entries per run. A recorded attempt can still have an inconclusive result. Uninstalling a tool restores eligibility subject to your existing filters.

![Codex Tool Radar with sample data](docs/images/radar.png)

AI analysis uses your Codex account by default. Generating recommendations can send filtered session titles, topic summaries, tool metadata and repository information to the selected model. OpenAI API usage is billed separately. Disabling AI uses local rules. GitHub searches still send search terms. Scheduled recommendations and third-party tool checks are off by default. Review a selected project before asking Codex to install it.

**A GitHub token is optional.** Tool Radar can use your existing GitHub CLI sign-in or search public repositories anonymously. Open **调用记录 → GitHub API → 刷新额度** to check your search and core limits without calling a model. New AI runs check GitHub before starting paid analysis.

Open **调用记录** (Call history) to filter recent runs by provider or status. Expand a run to see each model call and its token usage. The page separates estimated OpenAI API charges from the API-equivalent value of Codex usage. It also lists recent failures. You can resume eligible interrupted runs from the dashboard.

In OpenAI API mode, save the key and use **测试连接** to request the live model list without submitting work or generating a response. The plugin detects manually configured Windows HTTP proxies. It retries a transient connection failure once before sending a model request.

## Windows quick start

1. Open a local session in a desktop client with MCP Apps support. Install [Python 3.11+](https://www.python.org/downloads/windows/) with the Python launcher or add Python to PATH. Check `py -3 --version` or `python --version`. The installer looks for the desktop CLI and then a [Codex CLI](https://developers.openai.com/codex/cli/) on PATH with `codex plugin` support.
2. [Download the Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip). Choose **Extract All**, open the extracted folder, then double-click `install.cmd`. If you used the original marketplace, read the migration notes first.
3. After the local check passes, start a new local session. Find 工具雷达 under **More** in the sidebar and pin it. If the old UI persists, save your work, quit the desktop client and reopen it.

The ZIP requires no Git, Node.js, PowerShell 7 or API key. Double-click `check.cmd` to test the package or installed copy. It starts an isolated local MCP server, checks the UI and reads a blank snapshot without model calls. This test does not verify remote services, account access or sidebar policies.

Fresh ZIP installs from 0.9.6 keep the runtime in `CODEX_HOME/tool-radar-source` and pin the tested Python interpreter. You can move the download folder. Keep Python and the managed source in place. If you replace Python, run `install.cmd` again.

## Migrating from the original marketplace

Existing `jiayang-local` users can keep their installations. If you previously installed `codex-tool-radar@jiayang-plugins`, verify its source first. Turn off both scheduled tasks in the old settings and wait for autosave. Keep the same Codex home and restore the desired intervals after migration. Remove only that copy with `codex plugin remove codex-tool-radar@jiayang-plugins`. Keep the old marketplace while other plugins still use it.

## Install from GitHub

Choose one source only. Git installations require Git and a working `python.exe` 3.11+ on the desktop client's PATH. Run `.\install.ps1 -GitHub` from the extracted folder, or use the CLI directly.

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

## Update or uninstall

New Windows installations enable **工具雷达自动更新** on the first dashboard visit. The plugin checks the latest stable release every 24 hours and retains existing users’ preferences. Managed installations with a matching file receipt can update automatically. Other sources receive a notification only. Compatible running services switch builds between requests when idle. Right-click **工具雷达** in the left sidebar and select **刷新** to load the new interface. Legacy 1.0.0 connections require a one-time reconnection. This switch does not install or upgrade third-party recommendations.

Version 1.0.0 includes runtime files added in 0.14.0. If an older updater flags the file list change, use the new package or your original marketplace for a manual upgrade.

Turn off both schedules and automatic version updates. Wait for autosave before manually updating or removing the plugin. For managed ZIP installs, extract the new ZIP and run `update.cmd`. For legacy local installs, back up and extract over the original folder, run `update.cmd` and keep that folder. For Git installs, use `update.cmd` or run `codex plugin marketplace upgrade jiayang-tool-radar` followed by `codex plugin add codex-tool-radar@jiayang-tool-radar`.

Run `uninstall.cmd` to remove this standalone plugin and keep local settings, history and the registered source. If Python is unavailable, use `codex plugin remove codex-tool-radar@jiayang-tool-radar` after disabling schedules. Before switching origins, inspect the registered marketplace and remove only the confirmed standalone source with `codex plugin marketplace remove jiayang-tool-radar`.

[Development](DEVELOPMENT.md) · [Privacy and troubleshooting in Chinese](docs/USAGE.md) · [Third-party notices](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

Community project, unaffiliated with OpenAI.

## License

Codex Tool Radar is released under the [MIT License](LICENSE). Bundled third-party software retains its [original licenses](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt).
