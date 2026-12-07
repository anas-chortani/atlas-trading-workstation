<#
.SYNOPSIS
  Deploy the XAUUSD EMA50 Pullback EA to installed MetaTrader 5 terminals and compile it.

.DESCRIPTION
  For each selected terminal data folder (%APPDATA%\MetaQuotes\Terminal\<id>):
    1. copies XAUUSD_EMA50_Pullback.mq5 (and ExportBars.mq5) into MQL5\Experts|Scripts\XAUUSD_EMA50\
    2. compiles it with that installation's MetaEditor64.exe
    3. fails unless the compiler reports "0 errors, 0 warnings"
  With -UpdateBuildInfo the fresh .ex5 is copied back into the repository and
  mt5\BUILD_INFO.txt records the source hash that CI checks.

  Copying an EA never attaches it to a chart or places orders. Attach it yourself on a DEMO account first.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File strategies\xauusd_ema50\tools\deploy_mt5.ps1 -UpdateBuildInfo
.EXAMPLE
  ... -TerminalId D0E8209F77C8CF37AD8BF550E51FF075
#>
param(
  [string[]]$TerminalId = @(),
  [switch]$UpdateBuildInfo
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$ea = Join-Path $root "mt5\XAUUSD_EMA50_Pullback.mq5"
$script = Join-Path $root "mt5\ExportBars.mq5"
$base = Join-Path $env:APPDATA "MetaQuotes\Terminal"

function Get-SourceHash([string]$path) {
  $latin1 = [Text.Encoding]::GetEncoding(28591)
  $text = $latin1.GetString([IO.File]::ReadAllBytes($path)).Replace("`r`n", "`n")
  $sha = [Security.Cryptography.SHA256]::Create()
  return ([BitConverter]::ToString($sha.ComputeHash($latin1.GetBytes($text))) -replace "-", "").ToLower()
}

$terminals = Get-ChildItem $base -Directory | Where-Object { Test-Path (Join-Path $_.FullName "origin.txt") }
if ($TerminalId.Count) { $terminals = $terminals | Where-Object { $TerminalId -contains $_.Name } }
if (-not $terminals) { throw "No MetaTrader 5 terminal data folders found." }

$built = $null
foreach ($t in $terminals) {
  $install = (Get-Content (Join-Path $t.FullName "origin.txt") -Raw).Trim([char]0xFEFF, " ", "`r", "`n")
  $editor = Join-Path $install "MetaEditor64.exe"
  if (-not (Test-Path $editor)) { Write-Warning "Skip $($t.Name): MetaEditor not found in $install"; continue }
  $expertDir = Join-Path $t.FullName "MQL5\Experts\XAUUSD_EMA50"
  $scriptDir = Join-Path $t.FullName "MQL5\Scripts\XAUUSD_EMA50"
  New-Item -ItemType Directory -Force $expertDir, $scriptDir | Out-Null
  Copy-Item $ea $expertDir -Force
  Copy-Item $script $scriptDir -Force
  foreach ($item in @((Join-Path $expertDir "XAUUSD_EMA50_Pullback.mq5"), (Join-Path $scriptDir "ExportBars.mq5"))) {
    $log = [IO.Path]::ChangeExtension($item, ".log")
    & $editor "/compile:$item" "/log:$log" | Out-Null
    Start-Sleep -Milliseconds 500
    $result = (Get-Content $log -Encoding Unicode | Select-String "Result:" | Select-Object -Last 1).ToString()
    Write-Host "$($t.Name) [$install] $(Split-Path $item -Leaf): $result"
    if ($result -notmatch "0 errors, 0 warnings") { throw "Compile failed for $item - see $log" }
  }
  if (-not $built) { $built = @{ ex5 = (Join-Path $expertDir "XAUUSD_EMA50_Pullback.ex5"); install = $install } }
}

if ($UpdateBuildInfo -and $built) {
  Copy-Item $built.ex5 (Join-Path $root "mt5\XAUUSD_EMA50_Pullback.ex5") -Force
  $editorVersion = (Get-Item (Join-Path $built.install "MetaEditor64.exe")).VersionInfo.FileVersion
  @(
    "source_sha256=$(Get-SourceHash $ea)",
    "compile_result=0 errors, 0 warnings",
    "metaeditor_version=$editorVersion",
    "built_utc=$((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm'))"
  ) | Set-Content -Encoding ascii (Join-Path $root "mt5\BUILD_INFO.txt")
  Write-Host "Updated mt5\XAUUSD_EMA50_Pullback.ex5 and mt5\BUILD_INFO.txt"
}
