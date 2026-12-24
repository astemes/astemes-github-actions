. $PSScriptRoot\Common.ps1
Invoke-Cli 'lunit sandbox' '-OperationName LUnit -ProjectPath "C:\ws\sandbox\source\project.lvproj" -TestRunners 1 -ReportPath "C:\ws\out\sandbox.xml" -ClearIndex TRUE'
Invoke-Cli 'lunit own tests' '-OperationName LUnit -ProjectPath "C:\ws\lunit\tests" -TestRunners 1 -ReportPath "C:\ws\out\lunit.xml" -ClearIndex TRUE' 900
Get-ChildItem C:\ws\out -Filter *.xml | ForEach-Object { $_.Name; Get-Content $_.FullName -TotalCount 4 }
exit 0
