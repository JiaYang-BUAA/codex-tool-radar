#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Install', 'Update', 'Uninstall')]
    [string] $Action,
    [switch] $GitHub
)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw '此脚本适用于 Windows 和 PowerShell 7。' }
$market = 'jiayang-tool-radar'
$name = 'codex-tool-radar'
$root = Split-Path -Parent $PSScriptRoot
$repository = 'https://github.com/JiaYang-BUAA/codex-tool-radar.git'
$codex = $env:CODEX_APP_RUNTIME_CLI_PATH
if (-not $codex -or -not (Test-Path -LiteralPath $codex -PathType Leaf)) {
    $codex = (Get-Command codex -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
}
if (-not $codex) { throw '请先安装支持 codex plugin 的 Codex CLI。' }

function Invoke-CodexPlugin {
    param([string[]] $Arguments)
    $reply = & $codex plugin @Arguments --json
    if ($LASTEXITCODE -ne 0 -or -not $reply) {
        throw "Codex CLI 命令失败。codex plugin $($Arguments -join ' ')"
    }
    $reply | ConvertFrom-Json
}

function Get-MarketInstallation {
    param([string] $MarketName)
    (Invoke-CodexPlugin @('list', '--marketplace', $MarketName)).installed |
        Where-Object { $_.name -eq $name } | Select-Object -First 1
}

$installed = Get-MarketInstallation $market
if ($Action -ne 'Install' -and -not $installed) {
    Write-Host "未安装 $name@$market，无需操作。"
    return
}
if ($Action -eq 'Uninstall') {
    $homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
    $schedule = Join-Path $homeDir 'tool-radar/schedule-info.json'
    if ((Test-Path -LiteralPath $schedule) -and (Get-Content -LiteralPath $schedule -Raw | ConvertFrom-Json).registered) {
        throw '工具雷达还有定时任务。请在设置中关闭两个检查周期，等自动保存完成后再卸载。'
    }
    Invoke-CodexPlugin @('remove', "$name@$market") | Out-Null
    if (Get-MarketInstallation $market) { throw "卸载 $name 未成功。" }
    Write-Host "已卸载 $name，已保留插件来源、设置和历史。"
    return
}
if ($Action -eq 'Update' -and -not $installed.enabled) {
    Write-Host '插件已停用，跳过更新。'
    return
}
foreach ($legacy in 'jiayang-local', 'jiayang-plugins') {
    if ((Get-MarketInstallation $legacy).enabled) {
        throw "已有 $name@$legacy 启用。请先参照 README 迁移该插件，避免重复启动。"
    }
}
$python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $python -or (& $python.Source --version) -notmatch '^Python (\d+\.\d+)' -or [version] $Matches[1] -lt [version] '3.11') {
    throw '工具雷达需要 Python 3.11+。请检查 python --version。'
}

if ($Action -eq 'Install') {
    $source = if ($GitHub) { $repository } else { $root }
    $added = Invoke-CodexPlugin @('marketplace', 'add', $source)
    if ($added.marketplaceName -ne $market) { throw "插件市场名称与 $market 不符。" }
} else {
    $source = $installed.marketplaceSource
    if ($source.sourceType -eq 'local') {
        if (($source.source -replace '^\\\\\?\\', '') -ne $root) {
            throw '来源目录不同。请将新版 ZIP 覆盖解压到原目录，再从原目录运行 update.ps1。'
        }
    } elseif ($source.source -match '^(https://github\.com/|git@github\.com:)?JiaYang-BUAA/codex-tool-radar(\.git)?$') {
        Invoke-CodexPlugin @('marketplace', 'upgrade', $market) | Out-Null
    } else {
        throw '无法确认插件市场来源，请检查 codex plugin list --json。'
    }
}
$result = Invoke-CodexPlugin @('add', "$name@$market")
if (-not (Get-MarketInstallation $market).enabled) { throw "$name 尚未启用，请检查插件设置和工作区策略。" }
Write-Host "已安装 $name $($result.version)。请在新会话中打开插件。"
Write-Host '若使用定时检查，请在工具雷达设置中关闭周期，等自动保存完成后再恢复原周期以更新任务路径。'
