# Codex Tool Radar

[中文](README.md) · [Windows ZIP](https://github.com/JiaYang-BUAA/codex-tool-radar/releases/latest/download/codex-tool-radar-Windows.zip) · [Releases](https://github.com/JiaYang-BUAA/codex-tool-radar/releases)

Discover GitHub projects based on recent Codex work. Review suggestions, copy an installation prompt for selected repositories, see which skills you use and check upstream changes. The interface is in Chinese.

![Codex Tool Radar with sample data](docs/images/radar.png)

AI analysis uses your Codex account by default. Generating recommendations can send filtered session titles, topic summaries, tool metadata and repository information to the selected model. OpenAI API usage is billed separately. Disabling AI uses local rules. GitHub searches still send search terms. Scheduled runs are off by default. Review a selected project before asking Codex to install it.

## Requirements

A local Windows session, a desktop client with MCP Apps support, a CLI supporting `codex plugin`, and Python 3.11+ on PATH.

## Migrating from the original marketplace

Existing `jiayang-local` users can keep their installations. If you previously installed `codex-tool-radar@jiayang-plugins`, verify its source first. Turn off both scheduled tasks in the old settings and wait for autosave. Keep the same Codex home and restore the desired intervals after migration. Remove only that copy with `codex plugin remove codex-tool-radar@jiayang-plugins`. Keep the old marketplace while other plugins still use it.

## Install from GitHub

With Git installed, run the following in PowerShell.

```powershell
codex plugin marketplace add https://github.com/JiaYang-BUAA/codex-tool-radar.git
codex plugin add codex-tool-radar@jiayang-tool-radar
codex plugin list --marketplace jiayang-tool-radar --json
```

Check that the plugin is enabled. Open a new local session. Find the app in the sidebar and pin it. Use `codex plugin marketplace upgrade jiayang-tool-radar` for updates and `codex plugin remove codex-tool-radar@jiayang-tool-radar` to uninstall. Disable scheduled tasks before updating or uninstalling.

## Install from a ZIP

Choose a single source. Extract the complete Windows ZIP to a permanent folder, including hidden files. In PowerShell 7 run `pwsh -NoProfile -File .\install.ps1` from that folder. For updates, extract the new ZIP over the same folder and run `.\update.ps1`. To uninstall, run `.\uninstall.ps1`.

[Development](DEVELOPMENT.md) · [Privacy and troubleshooting in Chinese](docs/USAGE.md) · [Third-party notices](plugins/codex-tool-radar/THIRD_PARTY_NOTICES.txt)

Community project, unaffiliated with OpenAI.
