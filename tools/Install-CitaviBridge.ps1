# Windows PowerShell 5.1+. This script is part of the trusted, versioned checkout.
[CmdletBinding()]
param(
    [ValidateSet('Check','Initialize','Update','InstallDesktop','CheckUpdate','AutoUpdate','AutoStart')]
    [string]$Action = 'Check',
    [string]$ConnectionDir,
    [string]$ProjectName,
    [string]$CloudId,
    [string]$ProjectPath,
    [switch]$UseSelection,
    [switch]$ConfirmLocalWrites,
    [ValidateSet('readonly','LocalReadOnly','LocalWrites')][string]$Mode='readonly',
    [string]$DesktopConfig,
    [switch]$Offline
)
$ErrorActionPreference = 'Stop'
$kit = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$uv = (Get-Command uv.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$manifest = Get-Content -LiteralPath (Join-Path $kit 'kit-files.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifest.schema -ne 1 -or $manifest.kit_id -notmatch '^[a-f0-9]{64}$') {throw 'Invalid kit manifest.'}
$seen = @{}
foreach ($entry in $manifest.files) {
    $name = [string]$entry.path
    if (!$name -or $name -match '(^/|\\|:|(^|/)[.]{1,2}(/|$))' -or $seen.ContainsKey($name)) {throw 'Invalid or duplicate kit path.'}
    $seen[$name] = $true
    $full = $kit
    foreach ($part in $name.Split('/')) {
        $full = Join-Path $full $part
        if ((Get-Item -LiteralPath $full -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Kit contains a link.'}
    }
    if ((Get-FileHash -LiteralPath $full -Algorithm SHA256).Hash -ne $entry.sha256) {throw "Kit mismatch: $name"}
}
foreach ($required in 'LICENSE','NOTICE.md','setup.py','host_adapter.py','pyproject.toml','uv.lock','bridge/CitaviBridge.cs.in') {
    if (!$seen.ContainsKey($required)) {throw "Incomplete kit: $required"}
}
function Find-CitaviProgram {
    $candidates = @(
        (Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Citavi 7\bin\Citavi.exe')
        (Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Citavi 7\bin\Citavi.exe')
    )
    foreach ($key in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Citavi.exe',
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\Citavi.exe') {
        if (Test-Path -LiteralPath $key) { $candidates += (Get-Item -LiteralPath $key).GetValue('') }
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $file=Get-Item -LiteralPath $candidate
            if ($file.VersionInfo.ProductMajorPart -eq 7) { return $file }
        }
    }
}
if ($Action -eq 'Check') {
    $program=Find-CitaviProgram
    $addons=if ($program) { Join-Path $program.Directory.Parent.FullName 'AddOns' }
    [pscustomobject]@{KitId=$manifest.kit_id;Files=$seen.Count;Uv=$uv;Client='stdio';InitialMode='readonly'
        Citavi=$program.FullName;CitaviVersion=$program.VersionInfo.ProductVersion;AddOns=$addons
        SelectionMacro=(Join-Path $kit 'tools\Projekt-waehlen.cs')
        Connections=(Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'CitaviBridge\Connections')}
    return
}
if (!$ConnectionDir -or $ConnectionDir -notmatch '^[a-zA-Z]:[\\/]') {throw 'Choose an absolute local connection folder.'}
$dir=[IO.Path]::GetFullPath($ConnectionDir).TrimEnd('\')
if ($dir.Length -lt 4 -or $dir.StartsWith($kit+'\',[StringComparison]::OrdinalIgnoreCase) -or
    $kit.StartsWith($dir+'\',[StringComparison]::OrdinalIgnoreCase) -or $dir -eq $kit) {throw 'Keep connection and kit in separate folders.'}
$arguments=@('run','--locked','--python','3.12','--python-preference','only-managed','--project',$kit)
if ($Offline) {$arguments+='--offline'}
$arguments+=@('python','-B',(Join-Path $kit 'setup.py'))
$binding=Join-Path $dir 'machine.json'
if ($Action -in 'CheckUpdate','AutoUpdate','AutoStart') {
    if ($Offline) {throw 'Automatic updates require access to the official GitHub release.'}
    $auto = @('run','--offline','--no-project','--python','3.12','--python-preference','only-managed',
              'python','-I','-B',(Join-Path $kit 'tools\update_stable.py'),'--connection-dir',$dir)
    if ($DesktopConfig) { $auto+=@('--desktop-config',$DesktopConfig) }
    if ($Action -eq 'CheckUpdate') { $auto+='--check' }
    if ($Action -eq 'AutoStart') { $auto+='--start' }
    & $uv @auto
    if ($LASTEXITCODE -ne 0) {throw 'Update stopped. Check the private connection and the current version.'}
    return
}
if ($Action -eq 'Initialize') {
    if (Test-Path -LiteralPath $binding) {throw 'Already configured. Use Update to keep the binding.'}
    $arguments+=@('initialize','--connection-dir',$dir,'--uv',$uv)
    if ($UseSelection) {
        if ($ProjectName -or $CloudId -or $ProjectPath -or $Mode -ne 'readonly' -or $ConfirmLocalWrites) {throw 'Use selection on its own.'}
        $arguments+='--use-selection'
    } elseif ($ProjectPath) {
        if (!$ProjectName -or $CloudId) {throw 'Use only ProjectPath and ProjectName.'}
        if ($Mode -eq 'readonly') {$Mode='LocalReadOnly'}
        $arguments+=@('--project-name',$ProjectName,'--project-path',$ProjectPath,'--write-mode',$Mode)
        if ($ConfirmLocalWrites) { $arguments+='--confirm-local-writes' }
    } else {
        if (!$ProjectName -or !$CloudId -or $Mode -ne 'readonly' -or $ConfirmLocalWrites) {throw 'Supply the exact ProjectName and CloudId.'}
        $arguments+=@('--project-name',$ProjectName,'--cloud-id',$CloudId,'--write-mode','readonly')
    }
} else {
    if (!(Test-Path -LiteralPath $binding -PathType Leaf)) {throw 'Existing connection required.'}
    if ($Action -eq 'Update') {
        $arguments+=@('update','--connection-dir',$dir,'--uv',$uv)
    } else {
        if (!$DesktopConfig -or $DesktopConfig -notmatch '^[a-zA-Z]:[\\/].+\.json$') {throw 'Specify the intended Claude Desktop JSON config path.'}
        $arguments+=@('install-desktop','--connection-dir',$dir,'--config-file',$DesktopConfig)
    }
}
if ($Offline -and $Action -ne 'InstallDesktop') {$arguments+='--offline'}
$oldPath=$env:PYTHONPATH
$oldEnv=$env:UV_PROJECT_ENVIRONMENT
try {
    $env:PYTHONPATH=''
    $env:UV_PROJECT_ENVIRONMENT=Join-Path $kit '.venv'
    & $uv @arguments
    if ($LASTEXITCODE -ne 0) {throw "Setup failed ($LASTEXITCODE)."}
} finally {
    $env:PYTHONPATH=$oldPath
    $env:UV_PROJECT_ENVIRONMENT=$oldEnv
}
[pscustomobject]@{Action=$Action;Macro=(Join-Path $dir 'Citavi-Verbinden.cs');McpConfig=(Join-Path $dir 'claude-code.mcp.json');DesktopFragment=(Join-Path $dir 'claude-desktop.fragment.json')}
