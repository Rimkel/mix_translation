param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('e1', 'e2')]
    [string]$Sample,
    [switch]$Prepare,
    [switch]$Trace,
    [long]$TargetHwnd
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$runtime = Join-Path $PSScriptRoot '.ime-runtime/python/python3/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create interaction/.venv and install .[windows,test] first.'
}
if ($Prepare) {
    & $python -B (Join-Path $PSScriptRoot 'ime/prepare.py')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) {
    throw 'Run again with -Prepare to fetch PIME and the Rime dictionaries.'
}

$Sample = $Sample.ToLowerInvariant()
$name = if ($Sample -eq 'e1') { 'MixE1_Pinyin.txt' } else { 'MixE2_Translation.txt' }
$file = Join-Path $PSScriptRoot "verification/e/$name"
if ((Get-Item -LiteralPath $file).Length -ne 0) {
    throw 'The selected sample on disk must be empty. No document was changed.'
}
$appArguments = @('-B', '-m', 'desktop_interaction.ime_pilot', '--sample', $Sample)
if ($Trace) {
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    $tracePath = Join-Path $PSScriptRoot "verification/e/$Sample-$stamp.jsonl"
    $appArguments += @('--trace', $tracePath)
    Write-Host "Selected words and document readbacks will be recorded in $tracePath"
}
if ($PSBoundParameters.ContainsKey('TargetHwnd')) {
    if ($TargetHwnd -lt 1) { throw 'Invalid Notepad HWND.' }
    $appArguments += @('--target-hwnd', $TargetHwnd.ToString())
} else {
    Start-Process -FilePath 'notepad.exe' -ArgumentList ('"' + $file + '"') -WindowStyle Normal
}
Write-Host "Click the blank body of $name and press Ctrl+F6 when the panel is ready."
$env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
& $python @appArguments
exit $LASTEXITCODE
