BeforeAll {
    Import-Module "$PSScriptRoot/../CiVm.psm1" -Force
    . "$PSScriptRoot/../guest/common.ps1"
    . "$PSScriptRoot/../guest/job-lock.ps1"
}

Describe 'runner.yml' {
    BeforeAll {
        function Convert([string]$Yaml) {
            Import-Module powershell-yaml
            $parsed = ConvertFrom-Yaml $Yaml
            & (Get-Module CiVm) { param($y) ConvertTo-RunnerConfig $y } $parsed
        }
    }
    It 'accepts the template' {
        $config = Convert (Get-Content "$PSScriptRoot/../template/runner.yml" -Raw)
        $config.vmName | Should -Be 'ci-astemes'
        $config.repos.Count | Should -Be 0
    }
    It 'accepts the template with its examples switched on' {
        $text = (Get-Content "$PSScriptRoot/../template/runner.yml" -Raw) -replace '(?m)^#  ', '  ' -replace ': \[\]|: \{\}', ':' -replace 'acceptEulas: false', 'acceptEulas: true'
        $config = Convert $text
        $config.repos | Should -Be 'astemes/astemes-ci-runner'
        $config.labview[0].year | Should -Be 2026
        $config.niPackages.Count | Should -Be 3
        $config.env[0].name | Should -Be 'LV_RTE_HEADLESS'
    }
    It 'fills in defaults' {
        $config = Convert 'customer: acme'
        $config.labels | Should -Be 'ci-acme'
        $config.memoryGB | Should -Be 8
        $config.labview.Count | Should -Be 0
    }
    It 'survives the trip to the machine as JSON' {
        $config = Convert "customer: acme`nlabview: [{year: 2026}]" | ConvertTo-Json -Depth 5 | ConvertFrom-Json
        @($config.labview).Count | Should -Be 1
        $config.labview[0].bitness | Should -Be 64
        @($config.repos).Count | Should -Be 0
    }
    It 'refuses <why>' -TestCases @(
        @{ why = 'an unknown setting'; yaml = "customer: acme`nrepo: [a/b]"; message = "*unknown setting 'repo'*" }
        @{ why = 'a long customer name'; yaml = 'customer: a-very-long-customer'; message = '*1 to 12*' }
        @{ why = 'a bad repo name'; yaml = "customer: acme`nrepos: [b]"; message = '*owner/name*' }
        @{ why = 'the label of the existing runner'; yaml = "customer: acme`nlabels: [lv2020]"; message = '*existing Astemes runner*' }
        @{ why = 'two LabVIEWs on one port'; yaml = "customer: acme`nlabview: [{year: 2026}, {year: 2020}]"; message = '*own port*' }
        @{ why = 'NI packages without accepted licences'; yaml = "customer: acme`nni: {packages: [x]}"; message = '*acceptEulas*' }
    ) {
        { Convert $yaml } | Should -Throw $message
    }
}

Describe 'Windows answer file' {
    It 'is valid XML and keeps special characters in the password' {
        $xml = [xml](& (Get-Module CiVm) { New-UnattendXml -ComputerName ci-acme -User ci -Password 'a<&"b' -ProductKey '' -TimeZone UTC })
        $shell = $xml.unattend.settings[1].component | Where-Object { $_.name -eq 'Microsoft-Windows-Shell-Setup' }
        $shell.UserAccounts.LocalAccounts.LocalAccount.Password.Value | Should -Be 'a<&"b'
        $xml.OuterXml | Should -Not -Match 'ProductKey'
    }
    It 'carries a product key when there is one' {
        $xml = & (Get-Module CiVm) { New-UnattendXml -ComputerName ci-acme -User ci -Password x -ProductKey 'AAAAA-BBBBB' -TimeZone UTC }
        $xml | Should -Match '<ProductKey>AAAAA-BBBBB</ProductKey>'
    }
}

Describe 'Customer isolation' {
    BeforeAll {
        Set-CiRoot (Join-Path $TestDrive 'root')
        & (Get-Module CiVm) {
            [void](New-Item -ItemType Directory -Force (Get-CiPath 'vms/acme'))
            Save-CiState ([pscustomobject]@{ customer = 'acme'; address = '172.30.77.10'; repos = @('astemes/one') })
        }
    }
    It 'refuses a repo that belongs to another customer' {
        { & (Get-Module CiVm) { Assert-RepoOwnership ([pscustomobject]@{ customer = 'other'; repos = @('Astemes/One') }) } } |
            Should -Throw '*already belongs to the machine of acme*'
    }
    It 'lets a customer keep its own repo and address' {
        & (Get-Module CiVm) {
            Assert-RepoOwnership ([pscustomobject]@{ customer = 'acme'; repos = @('astemes/one') })
            Select-GuestAddress '172.30.77' 'acme'
        } | Should -Be '172.30.77.10'
    }
    It 'gives a new customer a free address' {
        & (Get-Module CiVm) { Select-GuestAddress '172.30.77' 'other' } | Should -Be '172.30.77.11'
    }
    It 'refuses a public repo unless it is allowed' {
        Mock Invoke-GitHub { [pscustomobject]@{ private = $false } } -ModuleName CiVm
        { & (Get-Module CiVm) { Assert-RepoAccess ([pscustomobject]@{ repos = @('a/b'); allowPublicRepos = $false }) } } | Should -Throw '*is public*'
        & (Get-Module CiVm) { Assert-RepoAccess ([pscustomobject]@{ repos = @('a/b'); allowPublicRepos = $true }) }
    }
}

Describe 'Runner hand-over' {
    BeforeEach {
        Mock Invoke-GitHub -ModuleName CiVm {
            $global:CiVmCalls += , "$Method $Path $($Body.labels -join ',')".Trim()
            if ($Method -eq 'GET') {
                [pscustomobject]@{ runners = @(
                        [pscustomobject]@{ id = 1; name = 'ci-acme-20260101000000' }
                        [pscustomobject]@{ id = 2; name = 'ci-acme-20260202000000' }
                        [pscustomobject]@{ id = 3; name = 'ci-acme-two-20260101000000' }
                        [pscustomobject]@{ id = 4; name = 'lv2020' })
                }
            }
        }
        $global:CiVmCalls = @()
    }
    AfterAll { Remove-Variable CiVmCalls -Scope Global }
    It 'gives only the new runner the real labels' {
        & (Get-Module CiVm) { Enable-NewRunner ([pscustomobject]@{ repos = @('a/b'); vmName = 'ci-acme'; labels = @('x', 'y') }) '20260202000000' }
        $global:CiVmCalls -notmatch '^GET' | Should -Be 'PUT repos/a/b/actions/runners/2/labels x,y'
    }
    It 'fails when the new runner is missing' {
        { & (Get-Module CiVm) { Enable-NewRunner ([pscustomobject]@{ repos = @('a/b'); vmName = 'ci-acme'; labels = @('x') }) '20260303000000' } } | Should -Throw '*not listed*'
    }
    It 'removes old runners of this machine and nothing else' {
        & (Get-Module CiVm) { Remove-RepoRunner @('a/b') 'ci-acme' -ExceptStamp '20260202000000' }
        $global:CiVmCalls -notmatch '^GET' | Should -Be 'DELETE repos/a/b/actions/runners/1'
    }
    It 'removes only the new runner after a failed rebuild' {
        & (Get-Module CiVm) { Remove-RepoRunner @('a/b') 'ci-acme' -OnlyStamp '20260202000000' }
        $global:CiVmCalls -notmatch '^GET' | Should -Be 'DELETE repos/a/b/actions/runners/2'
    }
}

Describe 'LabVIEW.ini' {
    It 'changes the given keys and keeps the rest' {
        $file = Join-Path $TestDrive 'LabVIEW.ini'
        Set-Content $file '[LabVIEW]', 'server.tcp.port=1', 'other=a=b'
        Set-IniValue $file LabVIEW ([ordered]@{ 'server.tcp.port' = 3363; 'server.tcp.enabled' = 'True' })
        Get-Content $file | Should -Be '[LabVIEW]', 'other=a=b', 'server.tcp.port=3363', 'server.tcp.enabled=True'
    }
    It 'creates a missing file' {
        $file = Join-Path $TestDrive 'new.ini'
        Set-IniValue $file LabVIEW ([ordered]@{ a = 1 })
        Get-Content $file | Should -Be '[LabVIEW]', 'a=1'
    }
}

Describe 'Job lock' {
    BeforeEach {
        $lock = Join-Path $TestDrive 'job.lock'
        Remove-Item $lock -ErrorAction SilentlyContinue
        $shell = (Get-Process -Id $PID).Path
        $other = Start-Process $shell '-NoProfile', '-Command', 'Start-Sleep 60' -PassThru
    }
    AfterEach { $other | Stop-Process -Force -ErrorAction SilentlyContinue }

    It 'makes the second job wait until the first is done' {
        Enter-JobLock $lock $other.Id
        $job = Start-Job -ArgumentList "$PSScriptRoot/../guest/job-lock.ps1", $lock, $PID {
            param($script, $lock, $id) . $script; Enter-JobLock $lock $id -PollSeconds 1; 'entered'
        }
        Start-Sleep 4
        $job.State | Should -Be 'Running'
        Exit-JobLock $lock $other.Id
        $job | Wait-Job -Timeout 20 | Receive-Job | Should -Be 'entered'
        (Get-LockOwner $lock).Id | Should -Be $PID
    }
    It 'ignores the lock of a job that was killed' {
        Enter-JobLock $lock $other.Id
        $other | Stop-Process -Force
        $other.WaitForExit()
        Enter-JobLock $lock $PID
        (Get-LockOwner $lock).Id | Should -Be $PID
    }
    It 'does not release the lock of another job' {
        Enter-JobLock $lock $other.Id
        Exit-JobLock $lock $PID
        (Get-LockOwner $lock).Id | Should -Be $other.Id
    }
}
