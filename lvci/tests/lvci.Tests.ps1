# Run with Pester 5: Invoke-Pester lvci/tests
# LabVIEWCLI is replaced by fake_labviewcli.py, so these tests need Python but no LabVIEW.

BeforeAll {
    $script:lvci = Join-Path $PSScriptRoot '../lvci.ps1'
    Import-Module (Join-Path $PSScriptRoot '../lvci.psm1') -Force -DisableNameChecking
    $script:onWindows = [IO.Path]::DirectorySeparatorChar -eq '\'
    $script:shell = (Get-Process -Id $PID).Path

    $script:saved = @{}
    foreach ($name in 'GITHUB_WORKSPACE', 'GITHUB_OUTPUT', 'GITHUB_ACTIONS', 'RUNNER_TEMP', 'LabVIEWPath', 'LabVIEWPort',
        'LVCI_LABVIEWCLI', 'LVCI_TIMEOUT_MINUTES', 'LVCI_ERROR_REPORTS', 'FAKE_ARGS', 'FAKE_MODE', 'FAKE_ARTIFACT') {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name)
    }

    function Invoke-Lvci {
        # A new process, as in a workflow step, so exit codes are real.
        $text = & $shell -NoProfile -NonInteractive -File $lvci @args 2>&1 | Out-String
        $exitCode = $LASTEXITCODE
        $outputs = @(Get-Content $env:GITHUB_OUTPUT -ErrorAction SilentlyContinue)
        $resultPath = $outputs -like 'result-path=*' -replace '^result-path=', '' | Select-Object -Last 1
        $result = $null
        $sent = @()
        if ($resultPath) { $result = Get-Content -Raw $resultPath | ConvertFrom-Json }
        if (Test-Path $env:FAKE_ARGS) { $sent = Get-Content -Raw $env:FAKE_ARGS | ConvertFrom-Json }
        [pscustomobject]@{ ExitCode = $exitCode; Text = $text; Outputs = $outputs; Result = $result; Sent = $sent }
    }
}

AfterAll {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
}

Describe 'lvci' {
    BeforeEach {
        # The space checks quoting in every test.
        $work = Join-Path $TestDrive ([guid]::NewGuid().ToString('N') + ' work')
        New-Item -ItemType Directory $work | Out-Null
        $work = (Get-Item $work).FullName
        $env:GITHUB_WORKSPACE = $work
        $env:GITHUB_OUTPUT = Join-Path $work 'output.txt'
        $env:GITHUB_ACTIONS = 'true'
        $env:RUNNER_TEMP = Join-Path $work 'temp'
        $env:LabVIEWPath = 'C:\Program Files (x86)\National Instruments\LabVIEW 2020\LabVIEW.exe'
        $env:LabVIEWPort = '3363'
        $env:LVCI_TIMEOUT_MINUTES = $null
        $env:FAKE_ARGS = Join-Path $work 'args.json'
        $env:FAKE_MODE = 'ok'
        $env:FAKE_ARTIFACT = $null
        $env:LVCI_ERROR_REPORTS = Join-Path $work 'reports'
        New-Item -ItemType Directory $env:LVCI_ERROR_REPORTS | Out-Null
        $fake = Join-Path $PSScriptRoot 'fake_labviewcli.py'
        if ($onWindows) {
            $env:LVCI_LABVIEWCLI = Join-Path $work 'LabVIEWCLI.cmd'
            Set-Content $env:LVCI_LABVIEWCLI "@python `"$fake`" %*" -Encoding Ascii
        } else {
            $env:LVCI_LABVIEWCLI = $fake
        }
    }

    Context 'test' {
        It 'reports the counts and succeeds when a test fails' {
            $env:FAKE_MODE = 'tests'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $run.Result.tests.total | Should -Be 3
            $run.Result.tests.failed | Should -Be 1
            $run.Result.tests.skipped | Should -Be 1
            $run.Sent[1] | Should -Be 'LUnit'
            $run.Sent[$run.Sent.IndexOf('-ProjectPath') + 1] | Should -Be (Join-Path $work 'tests')
            $run.Sent[$run.Sent.IndexOf('-ClearIndex') + 1] | Should -BeExactly 'TRUE'
        }
        It 'fails when no report is written, even if an old one exists' {
            New-Item -ItemType Directory (Join-Path $work 'logs') | Out-Null
            Set-Content (Join-Path $work 'logs/LabVIEWCLI_LUnit.xml') '<testsuites/>'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 1
            $run.Text | Should -Match 'wrote no report'
        }
        It 'fails when the report is not valid XML' {
            $env:FAKE_MODE = 'badreport'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 1
            $run.Result.error | Should -Match 'could not be read'
        }
    }

    Context 'test, when LabVIEW crashes' {
        BeforeEach {
            function Add-Class([string]$Path, [string]$Parent, [string]$Member) {
                $file = Join-Path $work $Path
                New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
                Set-Content $file "<LVClass><Item Name=`"$Parent`" Type=`"Parent`" URL=`"x`"/><Item Name=`"$Member`" Type=`"VI`" URL=`"x`"/></LVClass>"
            }
            Add-Class 'tests/B/B.lvclass' 'Test Case.lvclass' 'Setup.vi'
            Add-Class 'tests/A/A.lvclass' 'LUnit.lvlib:Test Case.lvclass' 'Test One.vi'
            Add-Class 'tests/Child/Child.lvclass' 'B.lvclass' 'Setup.vi'
            Add-Class 'tests/Mock/Mock.lvclass' 'Step.lvclass' 'Run.vi'
            Add-Class 'tests/Lib/Lib.lvclass' 'Test Case.lvclass' 'Test Lib.vi'
            Set-Content (Join-Path $work 'tests/All.lvproj') ('<Project><Item Name="My Computer" Type="My Computer">' +
                '<Item Name="B.lvclass" Type="LVClass" URL="../B/B.lvclass"/><Item Name="F" Type="Folder">' +
                '<Item Name="Child.lvclass" Type="LVClass" URL="../Child/Child.lvclass"/>' +
                '<Item Name="A.lvclass" Type="LVClass" URL="../A/A.lvclass"/></Item>' +
                '<Item Name="Mock.lvclass" Type="LVClass" URL="../Mock/Mock.lvclass"/>' +
                '<Item Name="Dependencies" Type="Dependencies"><Item Name="Lib.lvclass" Type="LVClass" URL="../Lib/Lib.lvclass"/>' +
                '<Item Name="V.lvclass" Type="LVClass" URL="/&lt;vilib&gt;/V.lvclass"/></Item></Item></Project>')
            $env:FAKE_MODE = 'crash'
        }
        It 'runs the test classes of the project one at a time and joins the reports' {
            $run = Invoke-Lvci test -Path tests/All.lvproj
            $run.ExitCode | Should -Be 0 -Because $run.Text
            Get-Content "$env:FAKE_ARGS.runs" | Should -Be 'All.lvproj', 'B.lvclass', 'Child.lvclass', 'A.lvclass'
            $run.Result.tests.total | Should -Be 3
            $run.Text | Should -Match '::warning.*one at a time'
            $xml = [xml](Get-Content -Raw (Join-Path $work 'logs/LabVIEWCLI_LUnit.xml'))
            $xml.testsuites.testsuite.Count | Should -Be 3
            $xml.testsuites.tests | Should -Be '3'
            $xml.testsuites.time | Should -Be '1.5'
        }
        It 'finds the test classes in a folder' {
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 0 -Because $run.Text
            Get-Content "$env:FAKE_ARGS.runs" | Should -Be 'tests', 'A.lvclass', 'B.lvclass', 'Child.lvclass', 'Lib.lvclass'
        }
        It 'fails without a report when a class crashes by itself, and names it' {
            $env:FAKE_MODE = 'crashclass'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 1
            $run.Result.error | Should -Match '^B\.lvclass: '
            Get-Content "$env:FAKE_ARGS.runs" | Should -Be 'tests', 'A.lvclass', 'B.lvclass', 'B.lvclass'
            Join-Path $work 'logs/LabVIEWCLI_LUnit.xml' | Should -Not -Exist
        }
        It 'tries a class once more when LabVIEW crashes in it' {
            $env:FAKE_MODE = 'crashonce'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 0 -Because $run.Text
            Get-Content "$env:FAKE_ARGS.runs" | Should -Be 'tests', 'A.lvclass', 'B.lvclass', 'B.lvclass', 'Child.lvclass', 'Lib.lvclass'
            $run.Result.tests.total | Should -Be 4
        }
        It 'does not try again after a failure without a crash' {
            $env:FAKE_MODE = 'crashnoreport'
            $run = Invoke-Lvci test -Path tests
            $run.ExitCode | Should -Be 1
            @(Get-Content "$env:FAKE_ARGS.runs").Count | Should -Be 1
        }
        It 'notices a crashed LabVIEW that stays open' {
            # Any program that does nothing for a while, under the name of LabVIEW.
            $program = Join-Path $work $(if ($onWindows) { 'LabVIEW.exe' } else { 'LabVIEW' })
            Copy-Item $(if ($onWindows) { "$env:windir\System32\PING.EXE" } else { (Get-Command sleep).Path }) $program
            $idle = Start-Process $program $(if ($onWindows) { '-n 60 127.0.0.1' } else { '60' }) -PassThru
            try {
                $watch = New-CrashWatch -LabVIEWPath $program -Since (Get-Date).AddSeconds(-2) -IdleSeconds 1
                & $watch | Should -BeFalse
                Start-Sleep 2
                & $watch | Should -BeFalse -Because 'there is no error report'
                Set-Content (Join-Path $env:LVCI_ERROR_REPORTS 'x.dmp') 'x'
                & $watch | Should -BeTrue
            } finally { $idle | Stop-Process -Force }
        }
        It 'stops a program when the check says so' {
            $clock = [Diagnostics.Stopwatch]::StartNew()
            $run = Invoke-ProcessWithTimeout -FilePath $shell -Arguments '-NoProfile', '-Command', 'Start-Sleep 60' -TimeoutSeconds 50 -StopWhen { $true }
            $run.Stopped | Should -BeTrue
            $run.TimedOut | Should -BeFalse
            $run.ExitCode | Should -Be 1
            $clock.Elapsed.TotalSeconds | Should -BeLessThan 30
        }
    }

    Context 'build' {
        It 'returns the built file, with spaces in its path' {
            $env:FAKE_ARTIFACT = Join-Path $work 'my package.nipkg'
            $run = Invoke-Lvci build -Path 'a b.lvproj' -BuildSpec 'My Package' -Version 1.2.3
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $run.Outputs | Should -Contain "artifact-path=$env:FAKE_ARTIFACT"
            $run.Sent[1] | Should -Be 'ExecuteVersionedBuildSpec'
            $run.Sent | Should -Contain 'My Package'
        }
        It 'succeeds without a file of the type, as LUnit builds do today' {
            $run = Invoke-Lvci build -Path a.lvproj -BuildSpec LUnit
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $run.Outputs | Should -Contain 'artifact-path='
            $run.Sent[1] | Should -Be 'ExecuteBuildSpec'
            $run.Sent | Should -Not -Contain '-Version'
        }
        It 'fails without a file of the type when one is required' {
            $run = Invoke-Lvci build -Path a.lvproj -BuildSpec LUnit -RequireArtifact
            $run.ExitCode | Should -Be 1
        }
        It 'fails when the reported file does not exist' {
            $env:FAKE_MODE = 'missing'
            $env:FAKE_ARTIFACT = Join-Path $work 'gone.nipkg'
            $run = Invoke-Lvci build -Path a.lvproj -BuildSpec LUnit
            $run.ExitCode | Should -Be 1
            $run.Result.error | Should -Match 'does not exist'
        }
    }

    Context 'vip' {
        It 'returns the package' {
            $env:FAKE_ARTIFACT = Join-Path $work 'lib-1.2.3.4.vip'
            $run = Invoke-Lvci vip -Path a.vipb -LabVIEWVersion 20.0 -Version 1.2.3
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $run.Result.artifactPath | Should -Be $env:FAKE_ARTIFACT
            $run.Sent[$run.Sent.IndexOf('-LabVIEWVersion') + 1] | Should -BeExactly '20.0'
        }
        It 'fails when no package is reported' {
            (Invoke-Lvci vip -Path a.vipb -LabVIEWVersion 20.0).ExitCode | Should -Be 1
        }
    }

    Context 'time limit and errors' {
        It 'stops the CLI and its children at the time limit' {
            $env:FAKE_MODE = 'hang'
            $env:LVCI_TIMEOUT_MINUTES = '0.05'
            $clock = [Diagnostics.Stopwatch]::StartNew()
            $run = Invoke-Lvci run -Operation MassCompile
            $clock.Elapsed.TotalSeconds | Should -BeLessThan 30
            $run.ExitCode | Should -Be 124 -Because $run.Text
            $run.Result.timedOut | Should -BeTrue
            $run.Text | Should -Match 'did not finish within'
            # The whole log, from the first line to the last.
            $run.Text | Should -Match 'fake log line'
            $run.Text | Should -Match 'test 100 done'
            $child = Get-Content "$env:FAKE_ARGS.pid"
            # In a Linux container a killed process can stay listed, using no memory.
            Get-Process -Id $child -ErrorAction SilentlyContinue |
                Where-Object { $_.WorkingSet64 -gt 0 } | Should -BeNullOrEmpty
        }
        It 'does not wait for a LabVIEW that stays open' {
            $env:FAKE_MODE = 'linger'
            $run = Invoke-Lvci run -Operation MassCompile
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $run.Result.durationSeconds | Should -BeLessThan 10
        }
        It 'keeps the exit code of LabVIEWCLI and shows the end of its log' {
            $env:FAKE_MODE = 'fail'
            $run = Invoke-Lvci run -Operation RunVIAnalyzer
            $run.ExitCode | Should -Be 3
            $run.Text | Should -Match '::error title=lvci::RunVIAnalyzer failed with exit code 3'
            $run.Text | Should -Match 'test 100 done'
            $run.Text | Should -Not -Match 'fake log line'
        }
        It 'accepts an exit code that is listed as success, and passes it on' {
            $env:FAKE_MODE = 'fail'
            # -File cannot pass a list, so call it as a workflow step does.
            & $shell -NoProfile -NonInteractive -Command "& '$lvci' run -Operation RunVIAnalyzer -SuccessExitCodes 0, 3; exit `$LASTEXITCODE" | Out-Null
            $LASTEXITCODE | Should -Be 3
            $path = (Get-Content $env:GITHUB_OUTPUT) -like 'result-path=*' -replace '^result-path=', ''
            (Get-Content -Raw $path | ConvertFrom-Json).success | Should -BeTrue
        }
        It 'only warns with -WarnOnly' {
            $env:FAKE_MODE = 'fail'
            $run = Invoke-Lvci run -Operation MassCompile -WarnOnly
            $run.ExitCode | Should -Be 0
            $run.Text | Should -Match '::warning title=lvci::MassCompile failed'
            $run.Text | Should -Not -Match '::error'
            $run.Result.success | Should -BeFalse
        }
        It 'does not print a password' {
            $command = "& '$lvci' run -Operation RunVIAnalyzer -OperationArguments '-ConfigPassword', 'hunter2'"
            $text = & $shell -NoProfile -NonInteractive -Command $command | Out-String
            $text | Should -Match 'ConfigPassword \*\*\*'
            $text | Should -Not -Match 'hunter2'
            Get-Content -Raw $env:FAKE_ARGS | Should -Match 'hunter2'
        }
        It 'explains a missing LabVIEWCLI' {
            $env:LVCI_LABVIEWCLI = Join-Path $work 'nowhere.exe'
            $run = Invoke-Lvci run -Operation MassCompile
            $run.ExitCode | Should -Be 1
            $run.Result.success | Should -BeFalse
        }
        It 'names the missing option' {
            $run = Invoke-Lvci build -Path a.lvproj
            $run.ExitCode | Should -Be 1
            $run.Text | Should -Match 'needs -BuildSpec'
        }
    }

    Context 'close' {
        It 'does not start LabVIEW just to close it' {
            $run = Invoke-Lvci close
            $run.ExitCode | Should -Be 0 -Because $run.Text
            $env:FAKE_ARGS | Should -Not -Exist
        }
    }

    Context 'headless mode' {
        It 'is <expected> for LabVIEW <year> with <mode>' -ForEach @(
            @{ year = 2020; mode = 'auto'; expected = $false }
            @{ year = 2025; mode = 'auto'; expected = $false }
            @{ year = 2026; mode = 'auto'; expected = $true }
            @{ year = 0; mode = 'auto'; expected = $true }
            @{ year = 2020; mode = 'always'; expected = $true }
            @{ year = 2026; mode = 'never'; expected = $false }
        ) {
            Test-UseHeadless $mode $year | Should -Be $expected
        }
        It 'reads the version from the path' {
            Get-LabVIEWYear $env:LabVIEWPath | Should -Be 2020
            Get-LabVIEWYear '/usr/local/natinst/LabVIEW-2026-64/labview' | Should -Be 2026
        }
        It 'is left out for LabVIEW 2020' {
            (Invoke-Lvci run -Operation MassCompile).Sent | Should -Not -Contain '-Headless'
        }
    }

    Context 'reading LabVIEWCLI output' {
        It 'reads the output of a real BuildVIP run' -Skip:([IO.Path]::DirectorySeparatorChar -ne '\') {
            $output = @(
                'LabVIEWCLI started logging in file:  C:\Users\User\AppData\Local\Temp\lvtemporary_868173.log'
                ''
                'Operation output: '
                'C:\actions-runner\_work\astemes-lunit\astemes-lunit\builds\VIPM\astemes_lib_lunit-2.1.2.6.vip'
                ''
                'BuildVIP operation succeeded.'
            )
            Get-ReportedPath $output vip |
                Should -Be 'C:\actions-runner\_work\astemes-lunit\astemes-lunit\builds\VIPM\astemes_lib_lunit-2.1.2.6.vip'
        }
        It 'does not take LabVIEW.exe for a built file' -Skip:([IO.Path]::DirectorySeparatorChar -ne '\') {
            $output = 'Using LabVIEW: "C:\Program Files\LabVIEW 2020\LabVIEW.exe"', 'Operation output: ', 'C:\out\My App.exe'
            Get-ReportedPath $output exe | Should -Be 'C:\out\My App.exe'
        }
    }

    Context 'paths' {
        It 'puts <path> in the workspace' -Skip:([IO.Path]::DirectorySeparatorChar -ne '\') -ForEach @(
            @{ path = 'source\a.lvproj' }, @{ path = '\source\a.lvproj' }, @{ path = './source/a.lvproj' }
        ) {
            Resolve-WorkspacePath $path | Should -Be (Join-Path $work 'source\a.lvproj')
        }
        It 'keeps a full path' {
            Resolve-WorkspacePath $work | Should -Be $work
        }
    }

    Context 'quoting' {
        It 'quotes <value>' -ForEach @(
            @{ value = 'plain'; expected = 'plain' }
            @{ value = ''; expected = '""' }
            @{ value = 'a b'; expected = '"a b"' }
            @{ value = 'C:\a b\'; expected = '"C:\a b\\"' }
            @{ value = 'say "hi"'; expected = '"say \"hi\""' }
        ) {
            ConvertTo-CommandLine @($value) | Should -BeExactly $expected
        }
    }
}
