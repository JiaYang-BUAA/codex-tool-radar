#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Install', 'Update', 'Uninstall', 'Check')]
    [string] $Action,
    [switch] $GitHub
)

$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Tool Radar requires Windows.' }
$arguments = @($Action)
if ($GitHub) { $arguments += '--github' }
& (Join-Path $PSScriptRoot 'launch.cmd') @arguments
if ($LASTEXITCODE -ne 0) { throw "Tool Radar $Action failed ($LASTEXITCODE). See the message above." }
