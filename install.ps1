#requires -Version 5.1
[CmdletBinding()]
param([switch] $GitHub)

& (Join-Path $PSScriptRoot 'scripts/manage.ps1') -Action Install -GitHub:$GitHub
