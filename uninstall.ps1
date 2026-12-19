#requires -Version 5.1
[CmdletBinding()]
param()

& (Join-Path $PSScriptRoot 'scripts/manage.ps1') -Action Uninstall
