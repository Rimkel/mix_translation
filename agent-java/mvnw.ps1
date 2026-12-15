# Local Maven bootstrap. Downloads are restricted to the official Maven Central artifact.
$ErrorActionPreference = 'Stop'
$mavenVersion = '3.9.11'
$toolDirectory = Join-Path $PSScriptRoot '.tools'
$mavenDirectory = Join-Path $toolDirectory "apache-maven-$mavenVersion"
$mavenCommand = Join-Path $mavenDirectory 'bin\mvn.cmd'
if (-not (Test-Path -LiteralPath $mavenCommand)) {
    New-Item -ItemType Directory -Force -Path $toolDirectory | Out-Null
    $archivePath = Join-Path $toolDirectory "apache-maven-$mavenVersion-bin.zip"
    $distributionUrl = "https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/$mavenVersion/apache-maven-$mavenVersion-bin.zip"
    $expectedHash = '03e2d65d4483a3396980629f260e25cac0d8b6f7f2791e4dc20bc83f9514db8d0f05b0479e699a5f34679250c49c8e52e961262ded468a20de0be254d8207076'
    Invoke-WebRequest -Uri $distributionUrl -OutFile $archivePath
    if ((Get-FileHash -LiteralPath $archivePath -Algorithm SHA512).Hash.ToLowerInvariant() -ne $expectedHash) { throw 'Maven distribution checksum mismatch' }
    Expand-Archive -LiteralPath $archivePath -DestinationPath $toolDirectory -Force
}
# Keep downloaded dependencies in this module, not in the user's global Maven repository.
& $mavenCommand "-Dmaven.repo.local=$PSScriptRoot/.m2/repository" '-f' (Join-Path $PSScriptRoot 'pom.xml') @args
exit $LASTEXITCODE
