param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, [long]::MaxValue)]
    [long]$TargetHwnd,
    [Parameter(Mandatory = $true)]
    [string]$ProcessPath,
    [string]$BackendUrl,
    [switch]$EnglishNonIme,
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$interactionRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$interactionPrefix = $interactionRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
if ([string]::IsNullOrWhiteSpace($ProcessPath) -or
    -not [IO.Path]::IsPathRooted($ProcessPath) -or
    $ProcessPath.IndexOfAny([char[]]'*?') -ge 0) {
    throw 'ProcessPath 必须是你明确选择的完整可执行文件路径，不能使用通配符。'
}
$selectedProcessPath = [IO.Path]::GetFullPath($ProcessPath)
if (-not (Test-Path -LiteralPath $selectedProcessPath -PathType Leaf)) {
    throw '明确指定的可执行文件路径不存在或不可读取。'
}
if ($PSBoundParameters.ContainsKey('BackendUrl')) {
    $parsedBackend = $null
    if ([string]::IsNullOrWhiteSpace($BackendUrl) -or
        -not [Uri]::TryCreate($BackendUrl, [UriKind]::Absolute, [ref]$parsedBackend) -or
        $parsedBackend.Scheme -notin @('http', 'https') -or
        -not [string]::IsNullOrEmpty($parsedBackend.UserInfo) -or
        -not [string]::IsNullOrEmpty($parsedBackend.Fragment)) {
        throw 'BackendUrl 必须是显式 HTTP(S) 地址，不能在 URL 中携带用户名、密码或片段。'
    }
}
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $runStamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    $OutputDirectory = Join-Path $interactionRoot "verification/d-runs/$runStamp"
}
if (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $interactionRoot $OutputDirectory
}
$runDirectory = [IO.Path]::GetFullPath($OutputDirectory)
if (-not $runDirectory.StartsWith($interactionPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'OutputDirectory 必须是 interaction 内的新子目录。'
}
if (Test-Path -LiteralPath $runDirectory) {
    throw "拒绝复用已有目录，请使用新目录：$runDirectory"
}
$checkedDirectory = $runDirectory
while ($checkedDirectory -ne $interactionRoot) {
    if (Test-Path -LiteralPath $checkedDirectory) {
        $directoryItem = Get-Item -LiteralPath $checkedDirectory -Force
        if (-not $directoryItem.PSIsContainer -or
            ($directoryItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw '输出目录不能经过普通文件、链接或 junction。'
        }
    }
    $checkedDirectory = [IO.Path]::GetDirectoryName($checkedDirectory)
    if ([string]::IsNullOrEmpty($checkedDirectory)) {
        throw '输出路径不在 interaction 内。'
    }
}
$taskPython = Join-Path $interactionRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython -PathType Leaf)) {
    throw '缺少 interaction/.venv；请先按 README 安装依赖。'
}
[IO.Directory]::CreateDirectory($runDirectory) | Out-Null
$appArguments = @('-m', 'desktop_interaction.external_app', '--target-hwnd',
                  $TargetHwnd.ToString([Globalization.CultureInfo]::InvariantCulture),
                  '--allow-exe', $selectedProcessPath, '--session', 'demo-001',
                  '--jsonl', (Join-Path $runDirectory 'events.jsonl'),
                  '--trace', (Join-Path $runDirectory 'trace.jsonl'))
if (-not [string]::IsNullOrWhiteSpace($BackendUrl)) {
    $appArguments += @('--backend-url', $BackendUrl)
}
if ($EnglishNonIme) {
    $appArguments += '--english-non-ime'
}
$env:PYTHONPATH = Join-Path $interactionRoot 'src'
Write-Host "显式目标 HWND：$TargetHwnd"
Write-Host "证据目录：$runDirectory"
Write-Host '仅绑定所选输入框；Ctrl+Alt+F6 验证，Ctrl+Alt+F8 翻译，Ctrl+Alt+F9 恢复。'
Write-Host '不会查找、启动或终止目标应用，不会注入 Enter；未验证的游戏保持关闭。'
& $taskPython @appArguments
exit $LASTEXITCODE
