# Installs one GitHub runner, for one repo, as a Windows service.
param([string]$Repo, [string]$Name, [string]$Label, [string]$Token, [pscredential]$Credential)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

# A short path, because LabVIEW projects have long ones.
$folder = "C:\r\$($Repo.Split('/')[1])"
[void](New-Item -ItemType Directory -Force $folder)
Expand-Archive C:\ci\payload\runner.zip $folder -Force

# Runs before and after every job, see job-lock.ps1.
@('ACTIONS_RUNNER_HOOK_JOB_STARTED=C:\ci\guest\job-started.ps1',
    'ACTIONS_RUNNER_HOOK_JOB_COMPLETED=C:\ci\guest\job-completed.ps1') | Set-Content "$folder\.env" -Encoding ASCII

$ErrorActionPreference = 'Continue'
# Not through Invoke-Native, whose error message would show the token.
& "$folder\config.cmd" --unattended --url "https://github.com/$Repo" --token $Token --name $Name `
    --labels $Label --no-default-labels --work _work --runasservice `
    --windowslogonaccount ".\$($Credential.UserName)" --windowslogonpassword $Credential.GetNetworkCredential().Password 2>&1 |
    ForEach-Object { Write-Host "  $_" }
if ($LASTEXITCODE) { throw "Registering the runner for $Repo failed with exit code $LASTEXITCODE." }
$ErrorActionPreference = 'Stop'

# Slow start-up of the machine must not leave the runner stopped.
$service = (Get-Content "$folder\.service" -Raw).Trim()
Invoke-Native sc.exe @('failure', $service, 'reset=', '86400', 'actions=', 'restart/10000/restart/60000/restart/60000')
