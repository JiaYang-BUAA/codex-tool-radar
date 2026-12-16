#requires -Version 7.0
[CmdletBinding()]
param()

& (Join-Path $PSScriptRoot 'scripts/manage.ps1') -Action Uninstall
