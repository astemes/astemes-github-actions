#Requires -Version 5.1
<#
.SYNOPSIS
    Creates, resets and rebuilds one isolated Windows CI machine per customer on Hyper-V.

.DESCRIPTION
    Run it on the Hyper-V host, as administrator. See README.md for the first trial.

    init       Prepare the host: folders, network and the YAML module.
    token      Store the GitHub token that registers runners. Asks for it.
    key        Store a Windows product key for one customer. Asks for it.
    base       Build the shared Windows disk from an installation ISO.
    rebuild    Build a customer's machine from its <customer>-ci-runner folder, or build it again.
    reset      Give a customer's machine a fresh working disk. -Customer all resets every machine.
    schedule   Reset every machine each night at -At.
    status     List the machines.
    remove     Delete a customer's machine, its disks and its runners.

.EXAMPLE
    .\ci-vm.ps1 base -Iso D:\iso\windows11.iso -Edition 'Windows 11 Enterprise Evaluation'

.EXAMPLE
    .\ci-vm.ps1 rebuild -Path C:\git\astemes-ci-runner
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('init', 'token', 'key', 'base', 'rebuild', 'reset', 'schedule', 'status', 'remove')]
    [string]$Command,

    # Where disks, state and secrets are kept.
    [string]$Root = $(if ($env:CIVM_ROOT) { $env:CIVM_ROOT } else { 'C:\AstemesCI' }),

    [string]$Customer,

    # rebuild: the customer's <customer>-ci-runner folder.
    [string]$Path,

    # base: Windows installation ISO, and the edition name inside it.
    [string]$Iso,
    [string]$Edition,
    [int]$DiskGB = 160,

    # schedule: local time of the nightly reset.
    [string]$At = '03:00',

    # reset, rebuild: how long to wait for a running job before giving up.
    [int]$WaitMinutes = 120,

    # reset: switch the machine off if it does not answer. A running job is lost.
    [switch]$Force,

    # rebuild: leave the failed disk attached, to look at it in Hyper-V Manager.
    [switch]$KeepFailed
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Import-Module (Join-Path $PSScriptRoot 'CiVm.psm1') -Force

function Assert-Given([string]$Name) {
    if (-not (Get-Variable $Name -ValueOnly -Scope Script)) { throw "$Command needs -$Name." }
}

Set-CiRoot $Root
Assert-Administrator
switch ($Command) {
    'init' { Initialize-CiHost }
    'token' { Set-CiSecret 'github-token' (Read-Host 'GitHub token' -AsSecureString) }
    'key' {
        Assert-Given Customer
        Set-CiSecret "windows-key-$Customer" (Read-Host 'Windows product key' -AsSecureString)
    }
    'base' {
        Assert-Given Iso
        New-CiBase -Iso $Iso -Edition $Edition -DiskGB $DiskGB
    }
    'rebuild' {
        Assert-Given Path
        Invoke-CiRebuild -Path $Path -WaitMinutes $WaitMinutes -KeepFailed:$KeepFailed
    }
    'reset' {
        Assert-Given Customer
        Invoke-CiReset -Customer $Customer -WaitMinutes $WaitMinutes -Force:$Force
    }
    'schedule' { Register-CiNightlyReset -Script $PSCommandPath -At $At }
    'status' { Get-CiStatus }
    'remove' {
        Assert-Given Customer
        Remove-CiMachine -Customer $Customer
    }
}
