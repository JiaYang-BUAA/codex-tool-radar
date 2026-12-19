@echo off
setlocal DisableDelayedExpansion
call "%~dp0scripts\launch.cmd" Uninstall
set "radar_rc=%errorlevel%"
if not defined TOOL_RADAR_NO_PAUSE pause
exit /b %radar_rc%
