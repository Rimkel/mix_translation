# Explicit opt-in runner: at most four provider calls using fixed public fixture text.
$ErrorActionPreference = 'Stop'
$moduleDirectory = Split-Path -Parent $PSScriptRoot
$reportDirectory = Join-Path $moduleDirectory 'target'
$reportPath = Join-Path $reportDirectory 'real-api-report.json'
$runId = [Guid]::NewGuid().ToString()
New-Item -ItemType Directory -Force -Path $reportDirectory | Out-Null
$report = [ordered]@{
    run_id = $runId
    verified_at = [DateTimeOffset]::Now.ToString('o')
    status = 'not_executed'
    translation_calls = 0
    max_translation_calls = 3
    max_model_calls = 4
}
if ([string]::IsNullOrWhiteSpace($env:DEEPSEEK_API_KEY)) {
    $report.status = 'blocked_missing_key'
    $report.reason = 'DEEPSEEK_API_KEY is missing from the process environment; no API request was made.'
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    [Console]::Error.WriteLine('DEEPSEEK_API_KEY is not configured in this process. No API requests made. Configure it securely, then rerun this script.')
    exit 2
}
# Invalidate stale results before compilation/default tests, which may stop before the real test.
[IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
$previousSwitch = $env:RUN_REAL_API_TESTS
$previousRunId = $env:REAL_API_RUN_ID
$verificationExit = 1
try {
    $env:RUN_REAL_API_TESTS = 'true'
    $env:REAL_API_RUN_ID = $runId
    & (Join-Path $moduleDirectory 'mvnw.ps1') '-q' '-Preal-api' '-Dit.test=DeepSeekRealApiIT' 'verify'
    $verificationExit = $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine('Verification runner failed before completion; diagnostic details suppressed.')
} finally {
    if ($null -eq $previousSwitch) {
        Remove-Item Env:RUN_REAL_API_TESTS -ErrorAction SilentlyContinue
    } else {
        $env:RUN_REAL_API_TESTS = $previousSwitch
    }
    if ($null -eq $previousRunId) {
        Remove-Item Env:REAL_API_RUN_ID -ErrorAction SilentlyContinue
    } else {
        $env:REAL_API_RUN_ID = $previousRunId
    }
}
$latest = $null
try { $latest = [IO.File]::ReadAllText($reportPath) | ConvertFrom-Json } catch { }
if ($null -eq $latest -or $latest.run_id -ne $runId -or $latest.status -eq 'not_executed') {
    $report.status = 'harness_failed'
    $report.reason = 'Build or test execution stopped without producing a report for this run.'
    $report.exit_code = $verificationExit
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $verificationExit = 1
}
exit $verificationExit
