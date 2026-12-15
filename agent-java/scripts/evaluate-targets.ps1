# Explicit paid evaluation; each eligible frozen case makes at most one call, never retries.
$ErrorActionPreference = 'Stop'
$moduleDirectory = Split-Path -Parent $PSScriptRoot
$reportDirectory = Join-Path $moduleDirectory 'target'
$reportPath = Join-Path $reportDirectory 'reply-target-evaluation-deepseek.json'
$runId = [Guid]::NewGuid().ToString()
New-Item -ItemType Directory -Force -Path $reportDirectory | Out-Null
$report = [ordered]@{run_id=$runId; verified_at=[DateTimeOffset]::Now.ToString('o'); status='not_executed'; model_calls=0}
if ([string]::IsNullOrWhiteSpace($env:DEEPSEEK_API_KEY)) {
    $report.status = 'blocked_missing_key'
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    [Console]::Error.WriteLine('DEEPSEEK_API_KEY is missing; no API calls made.')
    exit 2
}
[IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
$previousSwitch = $env:RUN_TARGET_EVALUATION
$previousRunId = $env:TARGET_EVALUATION_RUN_ID
$verificationExit = 1
try {
    $env:RUN_TARGET_EVALUATION = 'true'
    $env:TARGET_EVALUATION_RUN_ID = $runId
    & (Join-Path $moduleDirectory 'mvnw.ps1') '-q' '-Ptarget-eval' 'verify'
    $verificationExit = $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine('Evaluation runner failed; diagnostic details suppressed.')
} finally {
    if ($null -eq $previousSwitch) { Remove-Item Env:RUN_TARGET_EVALUATION -ErrorAction SilentlyContinue }
    else { $env:RUN_TARGET_EVALUATION = $previousSwitch }
    if ($null -eq $previousRunId) { Remove-Item Env:TARGET_EVALUATION_RUN_ID -ErrorAction SilentlyContinue }
    else { $env:TARGET_EVALUATION_RUN_ID = $previousRunId }
}
$latest = $null
try { $latest = [IO.File]::ReadAllText($reportPath) | ConvertFrom-Json } catch { }
if ($null -eq $latest -or $latest.run_id -ne $runId -or $latest.status -ne 'completed') {
    $report.status = 'harness_failed'
    $report.reason = 'Build or evaluation stopped without a completed report for this run.'
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $verificationExit = 1
}
exit $verificationExit
