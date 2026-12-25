# Lists the installed NI packages, for the weekly dependency check.
$nipkg = "$env:ProgramFiles\National Instruments\NI Package Manager\nipkg.exe"
if (Test-Path $nipkg) { & $nipkg list-installed | ForEach-Object { "$_" } }
