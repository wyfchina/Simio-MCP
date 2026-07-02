param(
    [string]$SourcePath = "dotnet\SimioMcpBridge.cs",
    [string]$OutputPath = "dotnet\bin\SimioMcpBridge.dll",
    [string]$SimioInstallPath = "D:\Program Files\Simio LLC\Simio"
)

$ErrorActionPreference = "Stop"

$source = (Resolve-Path -LiteralPath $SourcePath).Path
$output = Join-Path (Get-Location) $OutputPath
$outputDir = Split-Path -Parent $output
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null

$roslynDir = "C:\Program Files\PowerShell\7"
if (-not (Test-Path -LiteralPath (Join-Path $roslynDir "Microsoft.CodeAnalysis.CSharp.dll"))) {
    $roslynDir = $SimioInstallPath
}

Add-Type -Path (Join-Path $roslynDir "Microsoft.CodeAnalysis.dll")
Add-Type -Path (Join-Path $roslynDir "Microsoft.CodeAnalysis.CSharp.dll")

$runtimeDir = "C:\Program Files\dotnet\shared\Microsoft.NETCore.App\10.0.9"
if (-not (Test-Path -LiteralPath $runtimeDir)) {
    $runtimeDir = Get-ChildItem -LiteralPath "C:\Program Files\dotnet\shared\Microsoft.NETCore.App" -Directory |
        Sort-Object Name -Descending |
        Select-Object -First 1 -ExpandProperty FullName
}

$references = [System.Collections.Generic.List[Microsoft.CodeAnalysis.MetadataReference]]::new()
Get-ChildItem -LiteralPath $runtimeDir -Filter "*.dll" | ForEach-Object {
    try {
        [System.Reflection.AssemblyName]::GetAssemblyName($_.FullName) | Out-Null
        $references.Add([Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile($_.FullName))
    } catch {
    }
}

$syntaxTree = [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([System.IO.File]::ReadAllText($source))
$options = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new(
    [Microsoft.CodeAnalysis.OutputKind]::ConsoleApplication
)
$compilation = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create(
    "SimioMcpBridge",
    [Microsoft.CodeAnalysis.SyntaxTree[]]@($syntaxTree),
    $references,
    $options
)

$stream = [System.IO.File]::Open($output, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write)
try {
    $emit = $compilation.Emit($stream)
} finally {
    $stream.Dispose()
}
if (-not $emit.Success) {
    $errors = $emit.Diagnostics | Where-Object { $_.Severity -eq [Microsoft.CodeAnalysis.DiagnosticSeverity]::Error }
    $errors | ForEach-Object { $_.ToString() } | Write-Error
}

$runtimeConfig = @"
{
  "runtimeOptions": {
    "tfm": "net10.0",
    "framework": {
      "name": "Microsoft.NETCore.App",
      "version": "10.0.0"
    }
  }
}
"@
$runtimeConfig | Set-Content -LiteralPath (Join-Path $outputDir "SimioMcpBridge.runtimeconfig.json") -Encoding UTF8

Write-Output $output
