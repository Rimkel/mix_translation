param(
    [Parameter(Position = 0)]
    [ValidateSet('Build','Install','Enable','Start','Check','Status','Repair','Update','Editor','Verify','Switch','Uninstall')]
    [string]$Action = 'Status'
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Use a 64-bit Python 3.11+ to create interaction/.venv first.'
}
if ($Action -eq 'Verify') {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'ime/native/verify.py')
} elseif ($Action -eq 'Switch') {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'ime/native/switch_profile.py')
} else {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'ime/native/manage.py') $Action.ToLowerInvariant()
}
exit $LASTEXITCODE
