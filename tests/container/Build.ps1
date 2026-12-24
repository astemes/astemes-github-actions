. $PSScriptRoot\Common.ps1
Invoke-Cli 'build exe' '-OperationName ExecuteBuildSpec -ProjectPath "C:\ws\sandbox\source\project.lvproj" -TargetName "My Computer" -BuildSpecName "Application"'
Invoke-Cli 'build nipkg' '-OperationName ExecuteBuildSpec -ProjectPath "C:\ws\sandbox\source\project.lvproj" -TargetName "My Computer" -BuildSpecName "Package"'
Get-ChildItem C:\ws\sandbox\builds, C:\ws\builds, C:\ws\lunit\builds -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 15 | ForEach-Object { "$($_.FullName) $($_.Length)" }
exit 0
