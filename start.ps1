param([Parameter(ValueFromRemainingArguments=$true)][string[]]$AppArgs)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot 'capture\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path $PSScriptRoot 'interaction\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing Python environment; see README.md' }
& $python (Join-Path $PSScriptRoot 'integration\launch.py') @AppArgs
exit $LASTEXITCODE
