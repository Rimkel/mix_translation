$ErrorActionPreference = 'Stop'
$fixtureDirectory = [IO.Path]::GetFullPath($PSScriptRoot)
$interactionRoot = [IO.Path]::GetFullPath((Join-Path $fixtureDirectory '../..'))
$interactionPrefix = $interactionRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
$sourcePath = [IO.Path]::GetFullPath((Join-Path $fixtureDirectory 'UIAPlainEditor.cs'))
$outputPath = [IO.Path]::GetFullPath((Join-Path $fixtureDirectory 'UIAPlainEditor.exe'))
if (-not $fixtureDirectory.StartsWith($interactionPrefix, [StringComparison]::OrdinalIgnoreCase) -or
    -not $sourcePath.StartsWith($interactionPrefix, [StringComparison]::OrdinalIgnoreCase) -or
    -not $outputPath.StartsWith($interactionPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Fixture source and output must stay inside interaction.'
}
if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
    throw 'UIAPlainEditor.cs was not found beside this build script.'
}
$taskCompiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (-not (Test-Path -LiteralPath $taskCompiler -PathType Leaf)) {
    throw 'The .NET Framework 4.x 64-bit C# compiler is required.'
}
$compilerArguments = @('/nologo', '/target:winexe', '/platform:x64',
                       '/reference:System.Windows.Forms.dll',
                       '/reference:System.Drawing.dll',
                       '/reference:System.Web.Extensions.dll',
                       "/out:$outputPath", $sourcePath)
& $taskCompiler @compilerArguments
if ($LASTEXITCODE -ne 0) {
    throw "Editor fixture compilation failed (exit $LASTEXITCODE)."
}
Write-Output "Built $outputPath"
