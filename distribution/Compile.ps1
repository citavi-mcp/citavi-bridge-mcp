#requires -Version 7.2
param([Parameter(Mandatory)][string]$OutputDir,
      [string]$CitaviBin = (Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Citavi 7\bin'))
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Core' -or !('Microsoft.CodeAnalysis.CSharp.CSharpCompilation' -as [type])) {
    throw 'PowerShell 7.2+ including Roslyn is required.'
}
Write-Output "PowerShell $($PSVersionTable.PSVersion), Roslyn $([Microsoft.CodeAnalysis.CSharp.CSharpCompilation].Assembly.GetName().Version)"
$framework = Join-Path $env:windir 'Microsoft.NET\Framework\v4.0.30319'
$paths = foreach ($name in 'mscorlib','System','System.Core','System.Xml','System.Drawing','System.Windows.Forms','netstandard') {
    Join-Path $framework ($name + '.dll')
}
$paths += foreach ($name in 'Citavi.exe','SwissAcademic.dll','SwissAcademic.Citavi.dll','SwissAcademic.Controls.dll','SwissAcademic.Desktop.dll') {
    Join-Path $CitaviBin $name
}
foreach ($file in $paths) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required reference missing: $file" }
}
$refs = foreach ($file in $paths) { [Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile($file) }
$sources = foreach ($file in (Join-Path $OutputDir 'CitaviBridge-Makro.cs'), (Join-Path $PSScriptRoot 'AddOn.cs')) {
    [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([IO.File]::ReadAllText($file))
}
$options = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new(
    [Microsoft.CodeAnalysis.OutputKind]::DynamicallyLinkedLibrary).WithDeterministic($true).WithOptimizationLevel(
    [Microsoft.CodeAnalysis.OptimizationLevel]::Release)
$compilation = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create(
    'CitaviBridge', [Microsoft.CodeAnalysis.SyntaxTree[]]$sources,
    [Microsoft.CodeAnalysis.MetadataReference[]]$refs, $options)
$stream = [IO.File]::Open((Join-Path $OutputDir 'CitaviBridge.dll'), [IO.FileMode]::CreateNew)
try { $result = $compilation.Emit($stream) } finally { $stream.Dispose() }
$problems = @($result.Diagnostics | Where-Object { $_.Severity -in 'Error','Warning' })
if (!$result.Success -or $problems.Count) {
    $problems | ForEach-Object { $_.ToString() } | Select-Object -First 20
    throw 'Add-on compilation failed'
}
Write-Output 'CitaviBridge.dll compiled without warnings'
