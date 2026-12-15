# Explicit opt-in: 24 translation directions/terms cases plus 4 contextual drafts, at most 28 calls.
$ErrorActionPreference = 'Stop'
$moduleDirectory = Split-Path -Parent $PSScriptRoot
$reportDirectory = Join-Path $moduleDirectory 'target'
$reportPath = Join-Path $reportDirectory 'four-language-report.json'
$runId = [Guid]::NewGuid().ToString()
New-Item -ItemType Directory -Force -Path $reportDirectory | Out-Null
$report = [ordered]@{
    run_id = $runId
    status = 'not_executed'
    calls = 0
    max_calls = 28
    attempts_per_call = 1
}
if ([string]::IsNullOrWhiteSpace($env:DEEPSEEK_API_KEY)) {
    $report.status = 'blocked_missing_key'
    $report.reason = 'DEEPSEEK_API_KEY is missing from the process environment; no API request was made.'
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    [Console]::Error.WriteLine('DEEPSEEK_API_KEY is not configured in this process. No API requests made.')
    exit 2
}
[IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
$previousSwitch = $env:RUN_FOUR_LANGUAGE_REGRESSION
$previousRunId = $env:FOUR_LANGUAGE_RUN_ID
$verificationExit = 1
try {
    $env:RUN_FOUR_LANGUAGE_REGRESSION = 'true'
    $env:FOUR_LANGUAGE_RUN_ID = $runId
    & (Join-Path $moduleDirectory 'mvnw.ps1') '-q' '-Preal-api' '-Dit.test=FourLanguageRealApiIT' 'verify'
    $verificationExit = $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine('Verification runner failed; diagnostic details suppressed.')
} finally {
    if ($null -eq $previousSwitch) { Remove-Item Env:RUN_FOUR_LANGUAGE_REGRESSION -ErrorAction SilentlyContinue }
    else { $env:RUN_FOUR_LANGUAGE_REGRESSION = $previousSwitch }
    if ($null -eq $previousRunId) { Remove-Item Env:FOUR_LANGUAGE_RUN_ID -ErrorAction SilentlyContinue }
    else { $env:FOUR_LANGUAGE_RUN_ID = $previousRunId }
}
$latest = $null
try { $latest = [IO.File]::ReadAllText($reportPath) | ConvertFrom-Json } catch { }
if ($null -eq $latest -or $latest.run_id -ne $runId -or $latest.status -eq 'not_executed') {
    $report.status = 'harness_failed'
    $report.reason = 'Build or test execution did not produce a report for this run.'
    $report.exit_code = $verificationExit
    [IO.File]::WriteAllText($reportPath, ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $verificationExit = 1
}
exit $verificationExit
