param(
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$interactionRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$interactionPrefix = $interactionRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $runStamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    $OutputDirectory = Join-Path $PSScriptRoot "c-runs/$runStamp"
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

# All three evidence paths must stay in this workspace, including through links.
$checkedDirectory = $runDirectory
while ($checkedDirectory -ne $interactionRoot) {
    if (Test-Path -LiteralPath $checkedDirectory) {
        $directoryItem = Get-Item -LiteralPath $checkedDirectory -Force
        if (-not $directoryItem.PSIsContainer) {
            throw "输出路径不是目录：$checkedDirectory"
        }
        if ($directoryItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "输出路径不能经过链接或 junction：$checkedDirectory"
        }
    }
    $checkedDirectory = [IO.Path]::GetDirectoryName($checkedDirectory)
    if ([string]::IsNullOrEmpty($checkedDirectory)) {
        throw '输出路径不在 interaction 内。'
    }
}

$taskPython = Join-Path $interactionRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw '缺少 interaction/.venv；请先按 README 安装依赖。'
}
[IO.Directory]::CreateDirectory($runDirectory) | Out-Null
$tracePath = Join-Path $runDirectory 'trace.jsonl'
$eventsPath = Join-Path $runDirectory 'events.jsonl'
$inboxPath = Join-Path $runDirectory 'inbox.jsonl'
[IO.File]::WriteAllText($inboxPath, '', [Text.UTF8Encoding]::new($false))

$appArguments = @('-m', 'desktop_interaction', '--session', 'c-demo', '--mode', 'ambiguous',
                  '--timeout', '90', '--retain-cancelled', '--translation', 'C_v{draft_version}',
                  '--trace', $tracePath, '--jsonl', $eventsPath, '--inbox', $inboxPath)
$env:PYTHONPATH = Join-Path $interactionRoot 'src'
Write-Host 'C 场景：透明、穿透、移动缩放与候选选择'
Write-Host "证据目录：$runDirectory"
Write-Host '请先关闭此前的测试宿主，确认 Ctrl+Alt+F8/F9 注册成功；按 README 的 C 步骤操作，不按 Enter。'
Write-Host "入站文件：$inboxPath"
& $taskPython @appArguments
exit $LASTEXITCODE
