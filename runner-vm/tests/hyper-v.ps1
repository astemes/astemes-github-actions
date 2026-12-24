<#
.SYNOPSIS
    Builds, resets and rebuilds a real machine on this computer and checks the result.

.DESCRIPTION
    Runs on GitHub's windows-2022 runner, which has Hyper-V, and on any Hyper-V host
    as administrator. It uses its own root folder, but the network 'ci-nat' and the
    machine 'ci-selftest' are created for real. NI software and GitHub runners are left out.
#>
param(
    [Parameter(Mandatory)][string]$Iso,
    [string]$Edition,
    [string]$Root = 'D:\ci-selftest'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot '..\ci-vm.ps1'
$repo = Join-Path $Root 'selftest-ci-runner'

function Test-That([string]$What, [scriptblock]$Check) {
    if (-not (& $Check)) { throw "FAILED: $What" }
    Write-Host "PASS    $What" -ForegroundColor Green
}
function Invoke-InMachine([scriptblock]$Script) {
    $credential = & (Get-Module CiVm) { Get-GuestCredential selftest }
    Invoke-Command -VMName ci-selftest -Credential $credential -ScriptBlock $Script
}
function Get-Identity {
    $board = (Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_VirtualSystemSettingData -Filter "ElementName='ci-selftest'").BIOSGUID
    "$board $((Get-VMNetworkAdapter ci-selftest).MacAddress) $(Invoke-InMachine { (Get-CimInstance Win32_ComputerSystemProduct).UUID })"
}

[void](New-Item -ItemType Directory -Force $repo)
Copy-Item (Join-Path $PSScriptRoot '..\template\*') $repo -Recurse -Force
Set-Content "$repo\runner.yml" "customer: selftest`nvm: {cpus: 4, memoryGB: 4}`nenv: {SELFTEST: 'yes'}"
Set-Content "$repo\setup\10-restart.ps1" @'
if (-not (Test-Path C:\asked)) { Set-Content C:\asked 1; return 'restart' }
Set-Content C:\installed.txt 'customer software'
'@
Set-Content "$repo\verify\20-installed.ps1" "if (-not (Test-Path C:\installed.txt)) { throw 'not installed' }"

$clock = [Diagnostics.Stopwatch]::StartNew()
& $tool init -Root $Root
& $tool base -Root $Root -Iso $Iso -Edition $Edition -DiskGB 64
Write-Host "TIME    base disk: $([int]$clock.Elapsed.TotalSeconds) s"; $clock.Restart()
& $tool rebuild -Root $Root -Path $repo -KeepFailed
Write-Host "TIME    first build: $([int]$clock.Elapsed.TotalSeconds) s"

$identity = Get-Identity
Test-That 'customer setup ran, with a restart' { Invoke-InMachine { Test-Path C:\installed.txt } }
Test-That 'runner.yml variables are set' { (Invoke-InMachine { [Environment]::GetEnvironmentVariable('SELFTEST', 'Machine') }) -eq 'yes' }
Test-That 'password file and installers are gone' { -not (Invoke-InMachine { (Test-Path C:\Windows\Panther\unattend.xml) -or (Test-Path C:\ci\payload) }) }
Test-That 'GitHub is reachable' { (Invoke-InMachine { (Invoke-WebRequest https://api.github.com/zen -UseBasicParsing).StatusCode }) -eq 200 }
Test-That 'this host is not reachable from the machine' {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, 48123)
    New-NetFirewallRule -Name ci-selftest -DisplayName ci-selftest -Direction Inbound -Protocol TCP -LocalPort 48123 -Action Allow | Out-Null
    $listener.Start()
    try {
        $blocked = -not (Invoke-InMachine { [Net.Sockets.TcpClient]::new().ConnectAsync('172.30.77.1', 48123).Wait(4000) })
        # The same connection must work without the rules, or the check proves nothing.
        Get-VMNetworkAdapterAcl ci-selftest | Remove-VMNetworkAdapterAcl
        $open = Invoke-InMachine { [Net.Sockets.TcpClient]::new().ConnectAsync('172.30.77.1', 48123).Wait(4000) }
        $blocked -and $open
    } finally {
        $listener.Stop()
        Remove-NetFirewallRule -Name ci-selftest
        foreach ($range in '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10', '::/0') {
            Add-VMNetworkAdapterAcl -VMName ci-selftest -RemoteIPAddress $range -Direction Both -Action Deny
        }
    }
}

Invoke-InMachine { Set-Content C:\left-by-job.txt 1 }
$clock.Restart()
& $tool reset -Root $Root -Customer selftest
Write-Host "TIME    reset: $([int]$clock.Elapsed.TotalSeconds) s"
Test-That 'reset removes what a job left' { -not (Invoke-InMachine { Test-Path C:\left-by-job.txt }) }
Test-That 'reset keeps the installed software' { Invoke-InMachine { Test-Path C:\installed.txt } }
Test-That 'reset keeps the hardware identity' { (Get-Identity) -eq $identity }

Invoke-InMachine { Set-Content C:\left-by-job.txt 1 }
& $tool schedule -Root $Root -At 03:00
Start-ScheduledTask 'Reset CI machines'
do { Start-Sleep 3 } while ((Get-ScheduledTask 'Reset CI machines').State -eq 'Running')
Get-Content "$Root\logs\nightly-reset.log" -ErrorAction SilentlyContinue | ForEach-Object { "        $_" }
Test-That 'the nightly task resets the machine as SYSTEM' {
    (Get-ScheduledTaskInfo 'Reset CI machines').LastTaskResult -eq 0 -and -not (Invoke-InMachine { Test-Path C:\left-by-job.txt })
}
Unregister-ScheduledTask 'Reset CI machines' -Confirm:$false

Set-Content "$repo\verify\30-broken.ps1" "throw 'broken on purpose'"
Invoke-InMachine { Set-Content C:\before-failure.txt 1 }
$message = ''
try { & $tool rebuild -Root $Root -Path $repo } catch { $message = $_.Exception.Message }
Test-That 'a rebuild that fails its checks is reported' { $message -like '*broken on purpose*' }
& (Get-Module CiVm) { Wait-Guest ci-selftest (Get-GuestCredential selftest) }
Test-That 'the previous machine is back after a failed rebuild' { Invoke-InMachine { Test-Path C:\before-failure.txt } }
Test-That 'the failed disks are gone' { @(Get-ChildItem "$Root\vms\selftest" -Filter *.vhdx).Count -eq 2 }

Remove-Item "$repo\verify\30-broken.ps1"
& $tool rebuild -Root $Root -Path $repo
Test-That 'a second rebuild replaces the disk' { -not (Invoke-InMachine { Test-Path C:\before-failure.txt }) }
Test-That 'a rebuild keeps the hardware identity' { (Get-Identity) -eq $identity }
Test-That 'old disks are gone' { @(Get-ChildItem "$Root\vms\selftest" -Filter *.vhdx).Count -eq 2 }
& $tool status -Root $Root | Format-List
