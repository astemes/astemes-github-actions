# Compiles FakeCli.cs, puts the fake tools on PATH and at the paths the actions expect, and sets
# the variables a LabVIEW runner has. For throwaway machines only: it writes to Program Files.
param(
  [string] $Directory = "$env:RUNNER_TEMP\fake-cli"
)
$ErrorActionPreference = 'Stop'

New-Item -ItemType Directory -Force -Path $Directory | Out-Null
$labview = "$Directory\LabVIEWCLI.exe"
Add-Type -TypeDefinition (Get-Content -Raw "$PSScriptRoot\FakeCli.cs") -OutputAssembly $labview -OutputType ConsoleApplication
Copy-Item $labview "$Directory\g-cli.exe" -Force

$ni = "$env:ProgramFiles\National Instruments"
foreach ($tool in "$ni\NI Package Manager\nipkg.exe", "$ni\Package Builder\nipbcli.exe") {
  if (Test-Path $tool) { throw "$tool exists: this machine has real NI software" }
  New-Item -ItemType Directory -Force -Path (Split-Path $tool) | Out-Null
  Copy-Item $labview $tool
}

$Directory | Out-File -FilePath $env:GITHUB_PATH -Encoding utf8 -Append
@(
  "FAKE_CLI_LOG=$Directory\calls.jsonl"
  'LabVIEWPath=C:\Program Files (x86)\National Instruments\LabVIEW 2020\LabVIEW.exe'
  'LabVIEWPort=3363'
) | Out-File -FilePath $env:GITHUB_ENV -Encoding utf8 -Append
