param($Source,$Session,$Token,$Key,$ProjectPath,$Name,$Type,$Mode,$StopFile,$ReadyFile,$ResultFile,[int]$Seconds=60)
$ErrorActionPreference='Stop'
Add-Type -Path $Source -ReferencedAssemblies System.Xml
[ReviewResponder]::AllowedName=$Name;[ReviewResponder]::AllowedProjectType=$Type;[ReviewResponder]::Mode=$Mode
[IO.File]::WriteAllText($ReadyFile,'ready')
$r=[ReviewResponder]::Loop($Session,$Token,$Key,$ProjectPath,$StopFile,$Seconds)
[IO.File]::WriteAllText($ResultFile,$r,[Text.UTF8Encoding]::new($false))
