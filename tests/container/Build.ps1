. $PSScriptRoot\Common.ps1
Invoke-Cli 'build exe' '-OperationName ExecuteBuildSpec -ProjectPath "C:\ws\sandbox\source\project.lvproj" -TargetName "My Computer" -BuildSpecName "Application"'
Invoke-Cli 'build lunit source distribution' '-OperationName ExecuteBuildSpec -ProjectPath "C:\ws\lunit\source\LUnit Framework.lvproj" -TargetName "My Computer" -BuildSpecName "LUnit"'
Get-ChildItem C:\ws\sandbox\builds, C:\ws\builds, C:\ws\lunit\builds -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 15 | ForEach-Object { "$($_.FullName) $($_.Length)" }
exit 0
