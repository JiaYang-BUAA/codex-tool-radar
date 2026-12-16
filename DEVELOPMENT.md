# Build and test Codex Tool Radar

Use PowerShell 7, Python 3.11+ and Node.js 24 with npm. Run the following commands from the repository root.

```powershell
Push-Location plugins/codex-tool-radar
python -B -X utf8 -m unittest discover -s tests
npm.cmd ci --prefix ui --ignore-scripts
npm.cmd --prefix ui run build
npm.cmd --prefix ui test
node scripts/smoke-mcp.mjs
Pop-Location
python scripts/package.py
```

Python 3.11+ is required for the packaging script. Commit the rebuilt runtime assets and review dependency notices before distributing a release. Use synthetic test data. Never commit user profiles, usage history, settings, credentials or backups.

The packager writes `out/codex-tool-radar-Windows.zip` and `out/SHA256SUMS.txt` using a runtime allowlist. Extract the ZIP into a fresh folder and test `install.ps1`, `update.ps1` and `uninstall.ps1` with an isolated `CODEX_HOME`. Verify that `codex plugin list --marketplace jiayang-tool-radar --json` shows the expected version and enabled status. Keep development dependencies out of the installed directory.
