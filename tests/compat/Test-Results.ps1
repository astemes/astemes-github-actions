# Checks what the actions returned (RESULTS) and which LabVIEW tool calls they made (expected-calls.txt).
$ErrorActionPreference = 'Stop'
$problems = @()

$expected = @{
  'lunit-passing'         = 'success'
  'lunit-failing'         = 'failure'
  'lunit-failing-allowed' = 'success'
  'lunit-crash'           = 'failure'
  'lunit-gcli'            = 'success'
  'vi-analyzer'           = 'failure'
  'version'               = ''
  'build'                 = 'C:\fake build\Package.nipkg'
  'build-non-versioned'   = 'C:\fake build\Package.nipkg'
  'build-vip'             = 'C:\fake\fake_package-1.2.3.vip'
  'build-vip-gcli'        = 'C:\fake\fake_package-1.2.3.vip'
  'build-nipkg'           = 'C:\fake build\Package\fake-package_1.2.3_windows_all.nipkg'
  'deploy-nipkg'          = '1.2.3'
}
$actual = $env:RESULTS | ConvertFrom-Json
foreach ($name in $expected.Keys) {
  if ("$($actual.$name)" -cne $expected[$name]) {
    $problems += "$name returned '$($actual.$name)' instead of '$($expected[$name])'"
  }
}

if (-not (Test-Path "$env:GITHUB_WORKSPACE\site\index.html")) { $problems += 'buildDocs did not build a site' }

# One line per call, without the paths that differ between machines.
$calls = @(Get-Content $env:FAKE_CLI_LOG | ForEach-Object {
  $call = $_ | ConvertFrom-Json
  $line = (@($call.tool) + @($call.args | ForEach-Object { if ($_ -match '\s' -or $_ -eq '') { "`"$_`"" } else { $_ } })) -join ' '
  $line.Replace($env:GITHUB_WORKSPACE, '<workspace>').Replace($env:RUNNER_TEMP, '<temp>').Replace("${env:ProgramFiles(x86)}", '<programs>')
})
Write-Host "Calls made:"
$calls | ForEach-Object { Write-Host $_ }
$wanted = @(Get-Content "$PSScriptRoot\expected-calls.txt" | Where-Object { $_ -and $_ -notlike '#*' })
Compare-Object $wanted $calls -CaseSensitive | ForEach-Object {
  $problems += if ($_.SideIndicator -eq '<=') { "Missing call: $($_.InputObject)" } else { "Unexpected call: $($_.InputObject)" }
}

$problems | ForEach-Object { Write-Host "::error::$_" }
if ($problems) { exit 1 }
Write-Host "All results and $($calls.Count) calls are as expected"
