# Installs one part of the machine. The host calls it once per step and restarts
# Windows when it returns 'restart'. Every step can safely run again.
param(
    [Parameter(Mandatory)]
    [ValidateSet('windows', 'tools', 'ni', 'labview', 'packages', 'customer')]
    [string]$Step
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
$config = Get-CiConfig

function Install-WindowsSetting {
    # Nothing may put the machine to sleep or restart it during a job.
    Invoke-Native powercfg.exe @('/setactive', '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c')
    foreach ($setting in 'standby-timeout-ac', 'monitor-timeout-ac', 'hibernate-timeout-ac') {
        Invoke-Native powercfg.exe @('/change', $setting, '0')
    }
    # Updates come with a new base disk. Installed here they would be lost at the next reset.
    $update = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'
    [void](New-Item $update -Force)
    Set-ItemProperty $update NoAutoUpdate 1 -Type DWord
    Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1 -Type DWord
    Set-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System DisableAutomaticRestartSignOn 1 -Type DWord
    # Set-ExecutionPolicy fails here, because the host already relaxed the policy for this session.
    Set-ItemProperty HKLM:\SOFTWARE\Microsoft\PowerShell\1\ShellIds\Microsoft.PowerShell ExecutionPolicy RemoteSigned
}

function Install-Tool {
    Invoke-Native C:\ci\payload\git.exe @('/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES', '/SP-')
    Invoke-Native "$env:ProgramFiles\Git\cmd\git.exe" @('config', '--system', 'core.longpaths', 'true')

    Expand-Archive C:\ci\payload\lvpm.zip C:\ci\unpack -Force
    $lvpm = Get-ChildItem C:\ci\unpack -Recurse -Filter lvpm.exe | Select-Object -First 1
    [void](New-Item -ItemType Directory -Force C:\ci\lvpm)
    Copy-Item "$($lvpm.DirectoryName)\*" C:\ci\lvpm -Recurse -Force
    Remove-Item C:\ci\unpack -Recurse -Force
    Add-MachinePath C:\ci\lvpm
    # CI mode: never ask, never change a lock file, install into LabVIEW without starting it.
    Set-MachineVariable LVPM_CONFIG_CI 'true'

    foreach ($item in $config.env) { Set-MachineVariable $item.name $item.value }
}

function Install-NiSoftware {
    if (-not $config.niPackages) { return }
    $nipkg = "$env:ProgramFiles\National Instruments\NI Package Manager\nipkg.exe"
    if (-not (Test-Path $nipkg)) {
        $result = Invoke-Native C:\ci\payload\nipm.exe @('--quiet', '--accept-eulas', '--prevent-reboot') -Allow 0, -125071
        if ($result -eq -125071) { return 'restart' }
    }
    Add-MachinePath (Split-Path $nipkg)

    $known = & $nipkg feed-list | Out-String
    foreach ($feed in $config.niFeeds) {
        if (-not $known.Contains($feed)) { Invoke-Native $nipkg @('feed-add', $feed) }
    }
    Invoke-Native $nipkg @('update')
    # -125071: installed, and Windows must restart. Packages that are already there are skipped.
    $result = Invoke-Native $nipkg (@('install', '--accept-eulas', '-y') + @($config.niPackages)) -Allow 0, -125071
    if ($result -eq -125071) { 'restart' }
}

function Install-LabVIEWSetting {
    $first = $true
    foreach ($lv in $config.labview) {
        $exe = Get-LabVIEWPath $lv
        if (-not (Test-Path $exe)) { throw "LabVIEW $($lv.year) ($($lv.bitness)-bit) is not at $exe. Check ni.packages in runner.yml." }
        # LabVIEW 2026 reads its settings from the user's documents, older ones from beside LabVIEW.exe.
        $data = Join-Path ([Environment]::GetFolderPath('MyDocuments')) "LabVIEW Data\$($lv.year)($($lv.bitness)-bit)"
        [void](New-Item -ItemType Directory -Force $data)
        foreach ($ini in (Join-Path (Split-Path $exe) 'LabVIEW.ini'), (Join-Path $data 'LabVIEW.ini')) {
            Set-IniValue $ini LabVIEW ([ordered]@{
                    'server.tcp.enabled' = 'True'
                    'server.tcp.port'    = $lv.port
                    'server.tcp.access'  = '"+127.0.0.1;+localhost"'
                    'server.vi.access'   = '"+*"'
                })
        }
        if ($first) {
            # What the shared actions use when a workflow does not choose a version.
            Set-MachineVariable LabVIEWPath $exe
            Set-MachineVariable LabVIEWPort $lv.port
            $first = $false
        }
    }
}

function Install-VipPackage {
    if (-not (Test-Path C:\ci\repo\lvpm.toml)) { return }
    if (-not (Test-Path C:\ci\repo\lvpm.lock)) { throw 'lvpm.toml has no lvpm.lock beside it. Run "lvpm lock" and commit the file.' }
    Set-Location C:\ci\repo
    foreach ($lv in $config.labview) {
        Invoke-Native C:\ci\lvpm\lvpm.exe @('sync', '--locked', '--global', '--yes',
            '--labview-version', $lv.year, '--labview-bitness', $lv.bitness)
    }
}

function Install-CustomerSoftware {
    # A script that needs a restart returns 'restart' and is then run again.
    foreach ($script in Get-ChildItem C:\ci\repo\setup -Filter *.ps1 -ErrorAction SilentlyContinue | Sort-Object Name) {
        Write-Host "  setup\$($script.Name)"
        $output = @(& $script.FullName)
        if ($output -contains 'restart') { return 'restart' }
        $output | ForEach-Object { Write-Host "  $_" }
    }
}

switch ($Step) {
    'windows' { Install-WindowsSetting }
    'tools' { Install-Tool }
    'ni' { Install-NiSoftware }
    'labview' { Install-LabVIEWSetting }
    'packages' { Install-VipPackage }
    'customer' { Install-CustomerSoftware }
}
