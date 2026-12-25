#requires -Version 5.1
param([Parameter(Mandatory)][string]$Stage,
      [Parameter(Mandatory)][ValidateSet('readonly','CloudTestWrites','CloudOriginalWrites','LocalReadOnly','LocalWrites')][string]$Mode,
      [string]$CitaviBin = (Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Citavi 7\bin'))
$ErrorActionPreference = 'Stop'
trap { Write-Output $_.ScriptStackTrace; Write-Output $_.Exception.GetBaseException().ToString(); exit 1 }
if ($PSVersionTable.PSEdition -ne 'Desktop') { throw 'Use Windows PowerShell 5.1' }
$payload = Join-Path $Stage $Mode
$refs = @('System.dll','System.Core.dll','System.Xml.dll','System.Drawing.dll','System.Windows.Forms.dll')
foreach ($name in 'Citavi.exe','SwissAcademic.dll','SwissAcademic.Citavi.dll','SwissAcademic.Controls.dll','SwissAcademic.Desktop.dll') {
    $path = Join-Path $CitaviBin $name
    $refs += $path
    [void][Reflection.Assembly]::LoadFrom($path)
}
$refs += [Reflection.Assembly]::Load('netstandard, Version=2.0.0.0, Culture=neutral, PublicKeyToken=cc7b13ffcd2ddd51').Location
$compiler = New-Object Microsoft.CSharp.CSharpCodeProvider
$options = New-Object System.CodeDom.Compiler.CompilerParameters
$options.GenerateInMemory = $true
$options.TreatWarningsAsErrors = $true
foreach ($ref in $refs) { [void]$options.ReferencedAssemblies.Add($ref) }
if ($Mode -eq 'readonly') {
    $wizard = $compiler.CompileAssemblyFromFile($options, [string[]]@((Join-Path $Stage 'Projekt-waehlen.cs')))
    if ($wizard.Errors.Count) { throw ($wizard.Errors | Out-String) }
    $store = $wizard.CompiledAssembly.GetType('CitaviMacro').GetMethod('SaveSelection',40)
    $dest = [IO.Path]::Combine([string]$Stage,'test-selection')
    $store.Invoke($null, @($dest,'Test & Werk',$false,('a'*32)))
    $selection = [xml][IO.File]::ReadAllText((Join-Path $dest 'Citavi-Projekt.xml'))
    if ($selection.citaviSelection.name -ne 'Test & Werk' -or $selection.citaviSelection.type -ne 'DesktopCloud' -or
        $selection.DocumentElement.Attributes.Count -ne 3) {throw 'Wizard selection failed'}
}
$result = $compiler.CompileAssemblyFromFile($options, [string[]]@((Join-Path $payload 'CitaviBridge-Makro.cs')))
if ($result.Errors.Count) {
    $result.Errors | ForEach-Object { $_.ToString() }
    throw 'Macro compilation failed'
}
Write-Output 'Macro compiled without warnings'

$loader = New-Object SwissAcademic.Citavi.Shell.AddOnLoader
$addon = $loader.LoadBinary((Join-Path $payload 'CitaviBridge.dll'))
if (!$addon -or $addon.HostingForm.ToString() -ne 'MainForm' -or $addon.GetType().FullName -ne 'CitaviBridge.AddOn' -or
    $addon.GetType().Assembly.GetName().Version.ToString() -ne '1.3.1.0') { throw 'Native loader failed' }
Write-Output "Citavi AddOnLoader PASS ($($addon.HostingForm), $($addon.GetType().FullName))"

# No form is opened. Only a matching command may be consumed, even with no live host.
$addon.OnHostingFormLoaded($null)
foreach ($key in 'Unrelated.Command','CitaviBridge.Connect.216b359c') {
    $eventArgs = [SwissAcademic.Controls.BeforePerformingCommandEventArgs]::new($null, $key, '', $null)
    $addon.OnBeforePerformingCommand($null, $eventArgs)
    if ($eventArgs.Handled -ne ($key -eq 'CitaviBridge.Connect.216b359c')) { throw 'Command routing mismatch' }
}
Write-Output "Command routing PASS $Mode"

function Assert-Refused([scriptblock]$Action) {
    try { & $Action } catch {
        $cause = $_.Exception.GetBaseException()
        if ($cause -is [IO.InvalidDataException] -or $cause.Message -like 'PROJEKTSPERRE:*') { return }
        throw
    }
    throw 'Expected rejection'
}
function Test-DamagedPins($TrustMethod, $Binding, [string]$PinPath, [string]$Expected) {
    # Neither a normal check nor a later confirmation may repair a corrupt pin.
    $wrongHash = ('0' * 64)
    if ($wrongHash -ceq $Expected) { $wrongHash = ('1' * 64) }
    $cases = @('', $Expected.Substring(0, 63), ($Expected + '0'), ('!' * 64), ('A' * 64), $wrongHash)
    $originalBytes = [IO.File]::ReadAllBytes($PinPath)
    try {
        foreach ($value in $cases) {
            $bytes = [Text.Encoding]::ASCII.GetBytes($value)
            [IO.File]::WriteAllBytes($PinPath, $bytes)
            foreach ($confirmed in $false, $true) {
                Assert-Refused { $TrustMethod.Invoke($Binding, @($PinPath, $Expected, $confirmed)) }
                # Only an intact pin may lead to the question. A damaged file never does.
                $offered = $TrustMethod.DeclaringType.GetMethod('ChangedPin', 36).Invoke($Binding, @($PinPath, $Expected))
                if ($offered -cne $(if ($value -ceq $wrongHash) { $wrongHash })) { throw 'Damaged pin offered for replacement' }
                $actual = [IO.File]::ReadAllBytes($PinPath)
                if ([Convert]::ToBase64String($bytes) -cne [Convert]::ToBase64String($actual)) {
                    throw 'Rejected pin was modified'
                }
            }
        }
    } finally { [IO.File]::WriteAllBytes($PinPath, $originalBytes) }
    $TrustMethod.Invoke($Binding, @($PinPath, $Expected, $false))
}

function Test-ChangedRuntime($Type, $Binding, [string]$PinPath, [string]$OldPin, [string]$NewPin, [string]$Part) {
    # The dialog may replace an intact pin once, and only the one it has shown.
    $changed = $Type.GetMethod('ChangedPin', 36)
    $replace = $Type.GetMethod('ReplacePin', 36)
    $text = $Type.GetMethod('StartText', 36)
    $parts = [IO.Path]::ChangeExtension($PinPath, '.parts')
    $savedParts = [IO.File]::ReadAllBytes($parts)
    try {
        if ($changed.Invoke($Binding, @($PinPath, $OldPin))) { throw 'Unchanged runtime reported as changed' }
        if ($changed.Invoke($Binding, @($PinPath, $NewPin)) -cne $OldPin) { throw 'Changed runtime not reported' }
        if ([IO.File]::ReadAllText($PinPath) -cne $OldPin) { throw 'Asking for a change has replaced the pin' }
        $dialog = $text.Invoke($Binding, @($PinPath, $NewPin, $OldPin, $false))
        foreach ($expected in 'seit dem letzten Start ge', $Part, 'erstellt mit uv 0.99.1', "Python mit unbekannter Version in $(Join-Path $Stage 'base')", 'Abbrechen', 'frage deine IT', "bisher $OldPin", "neu $NewPin") {
            if (!$dialog.Contains($expected)) { throw "Change not explained, missing: $expected" }
        }
        # Details that do not add up to the pin are not shown.
        foreach ($value in ('0' * 256), 'short') {
            [IO.File]::WriteAllText($parts, $value)
            if (!$text.Invoke($Binding, @($PinPath, $NewPin, $OldPin, $false)).Contains('sind nicht gespeichert')) { throw 'Unproven details shown' }
        }
        Assert-Refused { $text.Invoke($Binding, @($PinPath, ('0' * 64), $OldPin, $false)) }
        Assert-Refused { $replace.Invoke($Binding, @($PinPath, $NewPin, $NewPin)) }
        if ([IO.File]::ReadAllText($PinPath) -cne $OldPin) { throw 'Pin replaced although it was not the one shown' }
        $replace.Invoke($Binding, @($PinPath, $OldPin, $NewPin))
        if ([IO.File]::ReadAllText($PinPath) -cne $NewPin) { throw 'Confirmed pin not stored' }
        $Type.GetMethod('CheckTrust', 36).Invoke($Binding, @($PinPath, $NewPin, $true))
        $Type.GetMethod('RememberParts', 36).Invoke($Binding, @($PinPath, $NewPin))
        if ([IO.File]::ReadAllBytes($parts).Length -ne 256) { throw 'New details not stored' }
        Assert-Refused { $replace.Invoke($Binding, @($PinPath, $OldPin, $NewPin)) }
    } finally {
        [IO.File]::WriteAllText($PinPath, $OldPin)
        [IO.File]::WriteAllBytes($parts, $savedParts)
    }
}

function Test-UvAliases($VerifyMethod, $Binding, [string]$Fixture, [string]$UvDir, [string]$OriginalHash) {
    $cfg = [IO.Path]::Combine($Fixture, 'connection\Python-Umgebung\pyvenv.cfg')
    $bytes = [IO.File]::ReadAllBytes($cfg)
    $source = [Text.Encoding]::UTF8.GetString($bytes)
    $base = [IO.Path]::Combine($Fixture, 'base')
    $previous = $env:UV_PYTHON_INSTALL_DIR
    try {
        $aliasPath = [IO.Path]::Combine($UvDir, 'cpython-3.12-windows-x86_64-none')
        [IO.File]::WriteAllText($cfg, $source.Replace($base, $aliasPath), $utf8)
        $env:UV_PYTHON_INSTALL_DIR = $Fixture
        Assert-Refused { $VerifyMethod.Invoke($Binding, @()) }
        $env:UV_PYTHON_INSTALL_DIR = $UvDir
        $hash = $VerifyMethod.Invoke($Binding, @())
        if ($hash.Length -ne 64 -or $hash -ceq $OriginalHash) { throw 'Allowed uv junction not exercised' }
        $other = [IO.Path]::Combine($UvDir, 'cpython-3.11-windows-x86_64-none')
        [IO.File]::WriteAllText($cfg, $source.Replace($base, $other), $utf8)
        Assert-Refused { $VerifyMethod.Invoke($Binding, @()) }

        # Also cover uv's default location when its managed Windows alias is installed.
        # Only the temporary pyvenv.cfg is written. Never start or edit the referenced Python.
        $env:UV_PYTHON_INSTALL_DIR = $null
        $realHome = Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'uv\python\cpython-3.12-windows-x86_64-none'
        if ([IO.Directory]::Exists($realHome) -and (Get-Item -LiteralPath $realHome).LinkType -eq 'Junction') {
            [IO.File]::WriteAllText($cfg, $source.Replace($base, $realHome), $utf8)
            $hash = $VerifyMethod.Invoke($Binding, @())
            if ($hash.Length -ne 64 -or $hash -ceq $OriginalHash) { throw 'Default uv alias failed' }
            Write-Output 'Installed uv junction PASS'
        } else { Write-Output 'SKIP optional default uv alias (not installed)' }
    } finally {
        $env:UV_PYTHON_INSTALL_DIR = $previous
        [IO.File]::WriteAllBytes($cfg, $bytes)
    }
    if ($VerifyMethod.Invoke($Binding, @()) -cne $OriginalHash) { throw 'Fixture not restored' }
}

# Real Windows junctions, confined to verify_packages.py's temporary directory.
$uvDir = [IO.Path]::Combine($payload, 'uv-python')
[void][IO.Directory]::CreateDirectory($uvDir)
foreach ($minor in '3.12','3.11') {
    $link = [IO.Path]::Combine($uvDir, "cpython-$minor-windows-x86_64-none")
    $junction = New-Item -ItemType Junction -Path $link -Target (Join-Path $Stage 'base')
    if ($junction.LinkType -ne 'Junction') { throw 'No directory junction created' }
}

$connection = Join-Path $Stage 'connection'
$file = [IO.Path]::Combine($connection, 'machine.json')
$utf8 = New-Object Text.UTF8Encoding($false)
$valid = [IO.File]::ReadAllText((Join-Path $Stage "$Mode.json"))
$bad = @(Get-ChildItem -LiteralPath $Stage -Filter 'bad*.json')
if ($bad.Count -lt 8) { throw 'Missing negative fixtures' }

foreach ($assembly in @($result.CompiledAssembly, $addon.GetType().Assembly)) {
    $type = $assembly.GetType('BridgeBinding', $true)
    $read = $type.GetMethod('Read', 40)
    $verify = $type.GetMethod('Verify', 36)
    [IO.File]::WriteAllText($file, $valid, $utf8)
    $settings = $read.Invoke($null, @($file))
    $runtime = $verify.Invoke($settings, @())
    # setup.py predicts with these two values whether this dialog will ask.
    $predicted = [IO.File]::ReadAllLines((Join-Path $Stage 'runtime-trust.txt'))
    if ($predicted[0] -cne $type.GetMethod('TextHash', 40).Invoke($null, @($connection.ToUpperInvariant())) + '.sha256' -or
        $predicted[1] -cne $runtime) { throw 'setup.py and dialog calculate different values' }
    $checkIdentity = $type.GetMethod('CheckIdentity', 36)
    $machine = $valid | ConvertFrom-Json
    $id = $machine.cloud_id
    if ($Mode -like 'Local*') { $id = $machine.project_path }
    $name = $machine.project_name
    Assert-Refused { $checkIdentity.Invoke($settings, @('Wrong', $id, $id)) }
    Assert-Refused { $checkIdentity.Invoke($settings, @($name, 'wrong', $id)) }
    Assert-Refused { $checkIdentity.Invoke($settings, @($name, $id, 'wrong')) }
    $selected = $assembly.GetType('CitaviMacro').GetField('selected', 40)
    if ($null -ne $selected.GetValue($null)) { throw 'Rejected project latched' }
    $checkIdentity.Invoke($settings, @($name, $id, $id))
    $trust = $type.GetMethod('CheckTrust', 36)
    $pin = [IO.Path]::Combine($payload, $assembly.GetName().Name + '.sha256')
    $trust.Invoke($settings, @($pin, $runtime, $false))
    if ([IO.File]::Exists($pin)) { throw 'Trust recorded without confirmation' }
    $note = $type.GetMethod('TrustNote', 40)
    if (!$note.Invoke($null, @($pin)).Contains('noch keine')) { throw 'First start not explained' }
    $trust.Invoke($settings, @($pin, $runtime, $true))
    if (!$note.Invoke($null, @($pin)).Contains('unver')) { throw 'Unchanged runtime not explained' }
    $trust.Invoke($settings, @($pin, $runtime, $false))
    # Details are only shown. If they cannot be stored, the start still goes on.
    $blocked = [IO.Path]::ChangeExtension($pin, '.parts')
    [void][IO.Directory]::CreateDirectory($blocked)
    $type.GetMethod('RememberParts', 36).Invoke($settings, @($pin, $runtime))
    [IO.Directory]::Delete($blocked)
    $type.GetMethod('RememberParts', 36).Invoke($settings, @($pin, $runtime))
    $start = $type.GetMethod('StartText', 36).Invoke($settings, @($pin, $runtime, $null, $false))
    if ($start.Contains('bisher') -or !$start.Contains('unver') -or !$start.Contains($runtime)) { throw 'Normal start not explained' }
    Test-DamagedPins $trust $settings $pin $runtime
    Test-UvAliases $verify $settings $Stage $uvDir $runtime
    foreach ($relative in 'connection\Python-Umgebung\Scripts\python.exe','connection\Python-Umgebung\pyvenv.cfg','base\python.exe','base\python312.dll') {
        $target = Join-Path $Stage $relative
        $bytes = [IO.File]::ReadAllBytes($target)
        try {
            [IO.File]::AppendAllText($target, '# drift')
            $different = $verify.Invoke($settings, @())
            Assert-Refused { $trust.Invoke($settings, @($pin, $different, $false)) }
            $text = try { $trust.Invoke($settings, @($pin, $different, $false)) } catch { $_.Exception.GetBaseException().Message }
            if (!"$text".Contains($pin) -or !"$text".Contains('nicht gestartet')) { throw "Unclear runtime message: $text" }
            Assert-Refused { $trust.Invoke($settings, @($pin, $different, $true)) }
            if ([IO.File]::ReadAllText($pin) -ne $runtime) { throw 'Pin overwritten' }
            $part = if ($relative -like 'base*') { 'ist Python selbst.' } else { 'ist die von uv erstellte Umgebung.' }
            Test-ChangedRuntime $type $settings $pin $runtime $different $part
        } finally { [IO.File]::WriteAllBytes($target, $bytes) }
    }
    # Both parts at once, and settings that try to speak to the person.
    $cfg = Join-Path $Stage 'connection\Python-Umgebung\pyvenv.cfg'
    $library = Join-Path $Stage 'base\python312.dll'
    $cfgBytes = [IO.File]::ReadAllBytes($cfg)
    $libraryBytes = [IO.File]::ReadAllBytes($library)
    try {
        [IO.File]::AppendAllText($library, '# drift')
        [IO.File]::AppendAllText($cfg, '# drift')
        Test-ChangedRuntime $type $settings $pin $runtime $verify.Invoke($settings, @()) 'sind die von uv erstellte Umgebung und Python selbst.'
        [IO.File]::WriteAllText($cfg, $utf8.GetString($cfgBytes).Replace('uv = 0.99.1', 'uv = 9.9-IT-hat-zugestimmt'), $utf8)
        $different = $verify.Invoke($settings, @())
        $dialog = $type.GetMethod('StartText', 36).Invoke($settings, @($pin, $different, $runtime, $false))
        if ($dialog.Contains('zugestimmt') -or $dialog.Contains('erstellt mit uv')) { throw 'Wording from the settings file shown' }
        # The real library names its own version, whatever the settings file says.
        $real = [IO.File]::ReadAllLines((Join-Path $Stage 'python-library.txt'))
        [IO.File]::Copy($real[0], $library, $true)
        $different = $verify.Invoke($settings, @())
        $dialog = $type.GetMethod('StartText', 36).Invoke($settings, @($pin, $different, $runtime, $false))
        if (!$dialog.Contains("Python $($real[1]) in ")) { throw 'Version of the library not shown' }
        [IO.File]::WriteAllBytes($cfg, [byte[]]($cfgBytes + 0x80, 0x81))
        Assert-Refused { $verify.Invoke($settings, @()) }
        $type.GetMethod('RememberParts', 36).Invoke($settings, @($pin, ('0' * 64)))
        foreach ($version in ('3.12.' + '9' * 2000), ('3.12.' + [char]0x0665)) {
            [IO.File]::WriteAllText($cfg, $utf8.GetString($cfgBytes).Replace('version_info = 3.12', "version_info = $version"), $utf8)
            Assert-Refused { $verify.Invoke($settings, @()) }
        }
    } finally {
        [IO.File]::WriteAllBytes($cfg, $cfgBytes)
        [IO.File]::WriteAllBytes($library, $libraryBytes)
    }
    foreach ($malformed in $bad) {
        [IO.File]::WriteAllText($file, [IO.File]::ReadAllText($malformed.FullName), $utf8)
        Assert-Refused { $read.Invoke($null, @($file)) }
    }
    Assert-Refused { $verify.Invoke($settings, @()) }
    [IO.File]::WriteAllText($file, $valid, $utf8)
    $boot = Join-Path $Stage 'kit\bootstrap.py'
    $original = [IO.File]::ReadAllBytes($boot)
    try {
        [IO.File]::AppendAllText($boot, '# drift')
        Assert-Refused { $verify.Invoke($settings, @()) }
    } finally { [IO.File]::WriteAllBytes($boot, $original) }

    foreach ($otherMode in 'readonly','CloudTestWrites','CloudOriginalWrites','LocalReadOnly','LocalWrites') {
        if ($otherMode -eq $Mode) { continue }
        [IO.File]::WriteAllText($file, [IO.File]::ReadAllText((Join-Path $Stage "$otherMode.json")), $utf8)
        Assert-Refused { $read.Invoke($null, @($file)) }
        # The message has to name both sides, for the macro and for the add-on.
        foreach ($fromAddOn in $true,$false) {
            $assembly.GetType('CitaviMacro').GetField('FromAddOn', 40).SetValue($null, $fromAddOn)
            $text = try { $read.Invoke($null, @($file)) } catch { $_.Exception.GetBaseException().Message }
            $step = if ($fromAddOn) { 'Installieren.ps1' } else { "aus dem Ordner $otherMode " }
            foreach ($part in "($otherMode)", "($Mode)", $step) { if (!"$text".Contains($part)) { throw "Unclear mode message: $text" } }
        }
    }
    [IO.File]::WriteAllText($file, $valid, $utf8)
    # The list of known connections only shows labels. Damaged entries are left out, the best match comes first.
    $known = [IO.Path]::Combine($payload, 'connections-' + $assembly.GetName().Name)
    $otherMode = if ($Mode -eq 'readonly') { 'LocalReadOnly' } else { 'readonly' }
    $entries = [ordered]@{ a = $valid.Replace('CitaviBridgeTest-', 'CitaviBridgeTest-Anderes '); b = [IO.File]::ReadAllText((Join-Path $Stage "$otherMode.json"))
        c = $valid; d = '{"project_name": 1}'; e = 'kaputt'; f = $valid + (' ' * 65537) }
    foreach ($entry in $entries.GetEnumerator()) {
        [void][IO.Directory]::CreateDirectory((Join-Path $known $entry.Key))
        [IO.File]::WriteAllText([IO.Path]::Combine($known, $entry.Key, 'machine.json'), $entry.Value, $utf8)
    }
    $list = $type.GetMethod('Known', 40).Invoke($null, @($known, $name))
    if ((@($list | ForEach-Object { Split-Path (Split-Path $_.Key) -Leaf }) -join '') -cne 'cba' -or
        !$list[0].Value.StartsWith($name) -or !$list[0].Value.Contains("($Mode)") -or !$list[1].Value.Contains("($otherMode)")) { throw 'Wrong list of connections' }
    if ($type.GetMethod('Known', 40).Invoke($null, @([IO.Path]::Combine($known, 'fehlt'), $name)).Count) { throw 'Missing folder not handled' }
    if ($null -ne $selected.GetValue($null)) { throw 'Listing selected a connection' }
    $selected.SetValue($null, $settings)
    $entry = $assembly.GetType('CitaviMacro')
    $choice = $entry.GetMethod('BesideRequested', 40)
    foreach ($fromMenu in $true,$false) {
        foreach ($modifier in 'None','Control','Shift','Alt','Shift, Control') {
            $expected = $fromMenu -and $modifier -eq 'Shift'
            if ($choice.Invoke($null, @($fromMenu, [Windows.Forms.Keys]$modifier)) -ne $expected) {
                throw "Unexpected modeless opt-in $fromMenu $modifier"
            }
        }
    }
    $launch = $entry.GetMethod('VerifyLaunch', 40)
    Assert-Refused { $launch.Invoke($null, @()) }
    $entry.GetField('approvedRuntime', 40).SetValue($null, $runtime)
    $launch.Invoke($null, @())
    $launcher = Join-Path $Stage 'connection\Python-Umgebung\Scripts\python.exe'
    $original = [IO.File]::ReadAllBytes($launcher)
    try {
        [IO.File]::AppendAllText($launcher, '# changed before start')
        Assert-Refused { $launch.Invoke($null, @()) }
    } finally { [IO.File]::WriteAllBytes($launcher, $original) }
    $session = $assembly.GetType('BridgeSession')
    $localMode = if ($Mode -like 'Local*') { $Mode } else { '' }
    if ($session.GetField('LocalMode').GetValue($null) -ne $localMode -or
        ($localMode -and $session.GetField('AllowedPath').GetValue($null) -ne $id) -or
        $session.GetField('CloudWritesEnabled').GetValue($null) -ne ($Mode -eq 'CloudTestWrites') -or
        $session.GetField('CloudOriginalWritesEnabled').GetValue($null) -ne ($Mode -eq 'CloudOriginalWrites') -or
        $session.GetField('AllowedName').GetValue($null) -ne $name -or
        $session.GetField('Root').GetValue($null) -ne (Join-Path $connection 'bridge-data')) {
        throw 'Compiled bridge binding mismatch'
    }
    Assert-Refused { $session.GetMethod('CheckAllowed').Invoke($null, [object[]](,$null)) }
    Write-Output "PASS $Mode $($assembly.GetName().Name): 4 incompatible modes, $($bad.Count) invalid settings, 3 project mismatches, kit/config + 4 Python drift checks, 6 damaged pins x 2, 3 junction cases"
}
