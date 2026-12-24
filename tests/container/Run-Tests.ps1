. $PSScriptRoot\Common.ps1
Invoke-Cli 'lunit sandbox' '-OperationName LUnit -ProjectPath "C:\ws\sandbox\source\project.lvproj" -TestRunners 1 -ReportPath "C:\ws\out\sandbox.xml" -ClearIndex TRUE'
Invoke-Cli 'lunit own tests' '-OperationName LUnit -ProjectPath "C:\ws\lunit\tests" -TestRunners 1 -ReportPath "C:\ws\out\lunit.xml" -ClearIndex TRUE' 900
Invoke-Cli 'vi analyzer' '-OperationName RunVIAnalyzer -ConfigPath "C:\ws\lunit\astemes-string-diff-utils\source" -ReportPath "C:\ws\out\via.html" -ReportSaveType HTML'
Invoke-Cli 'vi diff' '-OperationName CreateComparisonReport -VI1 "C:\ws\lunit\astemes-string-diff-utils\source\Find Index to Insert at.vi" -VI2 "C:\ws\lunit\astemes-string-diff-utils\source\Find Common Chars.vi" -ReportType HTMLSingleFile -ReportPath "C:\ws\out\diff.html"'
Get-ChildItem C:\ws\out -Filter *.xml | ForEach-Object { $t = Get-Content $_.FullName -Raw; "$($_.Name) tests=$(([regex]'<testcase').Matches($t).Count) failures=$(([regex]'<failure').Matches($t).Count) errors=$(([regex]'<error').Matches($t).Count)"; $t.Substring(0, [Math]::Min(500, $t.Length)) }
exit 0
