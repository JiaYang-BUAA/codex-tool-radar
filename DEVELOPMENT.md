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
python -B -X utf8 -m unittest discover -s scripts
python -B scripts/package.py
python -B scripts/smoke_install.py
```

Python 3.11+ is required for the packaging script. Commit the rebuilt runtime assets and review dependency notices before distributing a release. Use synthetic test data. Never commit user profiles, usage history, settings, credentials or backups.

The packager writes `out/codex-tool-radar-Windows.zip` and `out/SHA256SUMS.txt` using a runtime allowlist. The Windows smoke test uses a real plugin-capable desktop CLI, a temporary CODEX_HOME, a reduced PATH and a synthetic schedule flag. It tests missing Python, install, relocation, check, update, uninstall, protected schedules and retained settings. No actual scheduled task or model call is created. Run on a disposable Windows CI runner or in development with the current-user CLI. For releases also extract the ZIP into a fresh folder and test `install.ps1`, `update.ps1` and `uninstall.ps1` with an isolated `CODEX_HOME`. Verify that `codex plugin list --marketplace jiayang-tool-radar --json` shows the expected version and enabled status. Keep development dependencies out of the installed directory.

## Windows CI and releases

Windows CI runs on branch pushes and pull requests with Python 3.11 and Node 24. The installer test uses the pinned native Windows x64 binary from the official Codex npm package. No login, model key or personal profile is needed.

For a stable release, update the plugin and UI versions, rebuild the sidebar and put a matching heading at the top of CHANGELOG.md. Wait for Windows CI to pass on main before pushing the matching vMAJOR.MINOR.PATCH tag. Build Release reruns the Windows workflow on that tag, checks the version, and transfers the tested ZIP, checksums and release notes to a separate publish job. Only that job has repository write access. It checks the tag target and the ZIP digest before creating the release. Existing releases are never overwritten.

## Release checks

Run the UI build and both test suites before staging. Package a fresh checkout of the release commit so Git applies the repository line endings. Test the Windows installer and the previous updater against that archive. Include both codex-tool-radar-Windows.zip and SHA256SUMS.txt in the published, non-prerelease GitHub Release. Both the checksum file and GitHub release asset digest must match the download.

For the manual diagnostic, test OpenAI API and Codex routes with synthetic responses. Verify that opening a page, refreshing local statistics, insufficient evidence and local rules mode do not call a model. Confirm that model failures retain the previous report and that the two usage histories display together.

## Recommendation regression checks

Use an isolated `CODEX_HOME` and mocked GitHub and model clients. Check these cases in the Python and UI suites before packaging.

- A fresh profile uses `repeat_days = -2` (smart). Preserve a saved `0` (unrestricted). The 70% first-time target is a preference.
- Reusing a candidate pool skips repository search but still checks current metadata. Keep its original six-hour expiry. An AI batch can make one ranking call. The separate one-hour ranking cache requires exact inputs. A preview must leave successful reports and history intact.
- Keep installation detection evidence-based. Test changed sources, parent-managed skills, pause and resume across jobs, and the four-entry scheduled limit. Check that recommendations based on frequent use require at least three successful observations across two sessions after installation.
- Include `radar/batches.py`, `radar/efficiency.py` and `radar/update_run.py` in the packaged runtime. Older updaters may require a manual upgrade when the runtime file list changes.
