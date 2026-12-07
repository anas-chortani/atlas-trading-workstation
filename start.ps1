param([int]$Port = 8848, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$bundledPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $venvPython) {
    $projectPython = $venvPython
} elseif (Test-Path -LiteralPath $bundledPython) {
    $projectPython = $bundledPython
} else {
    $projectPython = (Get-Command python -ErrorAction Stop).Source
}
$runArgs = @((Join-Path $projectRoot 'run.py'), '--port', $Port)
if (-not $NoBrowser) { $runArgs += '--open' }
& $projectPython @runArgs
