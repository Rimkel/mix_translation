param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('switch', 'repeat', 'timeout', 'out_of_order')]
    [string]$Scenario,
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$interactionRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$interactionPrefix = $interactionRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $runStamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    $OutputDirectory = Join-Path $PSScriptRoot "b-runs/$runStamp-$Scenario"
}
if (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $interactionRoot $OutputDirectory
}
$runDirectory = [IO.Path]::GetFullPath($OutputDirectory)
if (-not $runDirectory.StartsWith($interactionPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'OutputDirectory 必须是 interaction 内的子目录。'
}

# Reject junctions/symlinks so a lexical in-workspace path cannot redirect writes.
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

$tracePath = Join-Path $runDirectory 'trace.jsonl'
$eventsPath = Join-Path $runDirectory 'events.jsonl'
foreach ($evidencePath in @($tracePath, $eventsPath)) {
    if (Test-Path -LiteralPath $evidencePath) {
        throw "拒绝混录已有证据，请使用新目录：$evidencePath"
    }
}
$taskPython = Join-Path $interactionRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw '缺少 interaction/.venv；请先按 README 安装依赖。'
}
[IO.Directory]::CreateDirectory($runDirectory) | Out-Null

$caseOptions = switch ($Scenario) {
    'switch'       { @('--mode', 'delay', '--delay', '30', '--timeout', '90', '--b-peer', '--translation', 'OLD_SWITCH_v{draft_version}') }
    'repeat'       { @('--mode', 'delay', '--delay', '20', '--timeout', '90', '--translation', 'REPEAT_v{draft_version}') }
    'timeout'      { @('--mode', 'delay', '--delay', '25', '--timeout', '5', '--translation', 'OLD_TIMEOUT_v{draft_version}') }
    'out_of_order' { @('--mode', 'out_of_order', '--delay', '20', '--timeout', '90', '--translation', 'ORDER_v{draft_version}') }
}
$appArguments = @('-m', 'desktop_interaction', '--session', "b-$Scenario", '--retain-cancelled',
                  '--trace', $tracePath, '--jsonl', $eventsPath) + $caseOptions
$env:PYTHONPATH = Join-Path $interactionRoot 'src'
Write-Host "B 场景：$Scenario"
Write-Host "证据目录：$runDirectory"
Write-Host '请先关闭此前的测试宿主，确认 Ctrl+Alt+F8/F9 注册成功；按 README 完成此场景后关闭窗口。'
& $taskPython @appArguments
exit $LASTEXITCODE
