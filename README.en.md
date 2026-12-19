# Codex Tool Radar

[中文](README.md) · [Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [Releases](https://github.com/JiaYang-BUAA/codex-tool-radar/releases)

Discover GitHub projects based on recent Codex work. Review suggestions, copy an installation prompt for selected repositories, see which skills you use and check upstream changes. The interface is in Chinese.

![Codex Tool Radar with sample data](docs/images/radar.png)

AI analysis uses your Codex account by default. Generating recommendations can send filtered session titles, topic summaries, tool metadata and repository information to the selected model. OpenAI API usage is billed separately. Disabling AI uses local rules. GitHub searches still send search terms. Scheduled runs are off by default. Review a selected project before asking Codex to install it.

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

Turn off both schedules and wait for autosave before updating or removing the plugin. For managed ZIP installs, extract the new ZIP and run `update.cmd`. For legacy local installs, back up and extract over the original folder, run `update.cmd` and keep that folder. For Git installs, use `update.cmd` or run `codex plugin marketplace upgrade jiayang-tool-radar` followed by `codex plugin add codex-tool-radar@jiayang-tool-radar`.

Run `uninstall.cmd` to remove this standalone plugin and keep local settings, history and the registered source. If Python is unavailable, use `codex plugin remove codex-tool-radar@jiayang-tool-radar` after disabling schedules. Before switching origins, inspect the registered marketplace and remove only the confirmed standalone source with `codex plugin marketplace remove jiayang-tool-radar`.

[Development](DEVELOPMENT.md) · [Privacy and troubleshooting in Chinese](docs/USAGE.md) · [Third-party notices](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

Community project, unaffiliated with OpenAI.
