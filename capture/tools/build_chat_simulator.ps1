param([switch]$Staged)

$ErrorActionPreference = 'Stop'
$captureRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $captureRoot '.venv\Scripts\python.exe'
$spec = Join-Path $captureRoot 'packaging\chat_simulator.spec'
$work = [System.IO.Path]::GetFullPath((Join-Path $captureRoot 'build\chat_simulator'))
$outputFolder = if ($Staged) { 'build\simulator-distribution' } else { 'dist' }
$dist = [System.IO.Path]::GetFullPath((Join-Path $captureRoot $outputFolder))
$cache = [System.IO.Path]::GetFullPath((Join-Path $captureRoot 'build\pyinstaller-cache'))
$temporary = [System.IO.Path]::GetFullPath((Join-Path $captureRoot '.tmp\simulator-build'))
$capturePrefix = $captureRoot.TrimEnd('\') + '\'
foreach ($target in @($work, $dist, $cache, $temporary)) {
    if (-not $target.StartsWith($capturePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing build output outside capture: $target"
    }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python environment missing: $python"
}
& $python -c "import PyInstaller; assert PyInstaller.__version__ == '6.22.3', PyInstaller.__version__"
if ($LASTEXITCODE -ne 0) {
    throw 'Install capture/requirements-simulator-build.txt in capture/.venv first.'
}

# Process-local settings keep PyInstaller caches and temporary output in capture.
$saved = @{}
foreach ($name in @('PYINSTALLER_CONFIG_DIR', 'TMP', 'TEMP', 'PYTHONIOENCODING', 'PATH')) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
try {
    foreach ($directory in @($work, $dist, $cache, $temporary)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
    $env:PYINSTALLER_CONFIG_DIR = $cache
    $env:TMP = $temporary
    $env:TEMP = $temporary
    $env:PYTHONIOENCODING = 'utf-8'
    # Native DLL discovery must not pick similarly named libraries from unrelated
    # tools on PATH (for example Poppler's ICU instead of Windows' ICU shim).
    $basePython = (& $python -c 'import sys; print(sys.base_prefix)').Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Cannot resolve the base Python directory.' }
    $nativePaths = @((Split-Path -Parent $python), $basePython,
                     (Join-Path $basePython 'DLLs'),
                     (Join-Path $env:SystemRoot 'System32'),
                     $env:SystemRoot, (Join-Path $env:SystemRoot 'SysWOW64'))
    $env:PATH = ($nativePaths | Select-Object -Unique) -join ';'
    & $python -m PyInstaller --noconfirm --clean --workpath $work --distpath $dist $spec
    if ($LASTEXITCODE -ne 0) { throw "Simulator build failed with exit code $LASTEXITCODE" }
    $readme = Join-Path $captureRoot 'README-simulator.md'
    if (Test-Path -LiteralPath $readme -PathType Leaf) {
        Copy-Item -LiteralPath $readme -Destination (Join-Path $dist 'ChatSimulator\README-simulator.md')
    }
    Get-ChildItem -LiteralPath (Join-Path $captureRoot 'packaging') -File -Filter '*.txt' |
        Copy-Item -Destination (Join-Path $dist 'ChatSimulator')
    Write-Output (Join-Path $dist 'ChatSimulator\ChatSimulator.exe')
}
finally {
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
    }
}
