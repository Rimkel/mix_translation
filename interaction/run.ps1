param([Parameter(ValueFromRemainingArguments=$true)][string[]]$AppArgs)
$ErrorActionPreference = 'Stop'
$env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
& (Join-Path $PSScriptRoot '.venv/Scripts/python.exe') -m desktop_interaction @AppArgs
exit $LASTEXITCODE
