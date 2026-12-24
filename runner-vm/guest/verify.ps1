# Checks the finished machine before it takes over. Runs the customer's own checks last.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
$config = Get-CiConfig

Invoke-Native git.exe @('--version')
Invoke-Native lvpm.exe @('--version')
foreach ($lv in $config.labview) {
    if (-not (Test-Path (Get-LabVIEWPath $lv))) { throw "LabVIEW $($lv.year) ($($lv.bitness)-bit) is missing." }
}
foreach ($script in Get-ChildItem C:\ci\repo\verify -Filter *.ps1 -ErrorAction SilentlyContinue | Sort-Object Name) {
    Write-Host "  verify\$($script.Name)"
    $global:LASTEXITCODE = 0
    & $script.FullName | ForEach-Object { Write-Host "  $_" }
    if ($global:LASTEXITCODE) { throw "verify\$($script.Name) ended with exit code $global:LASTEXITCODE." }
}
