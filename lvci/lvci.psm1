# Functions behind lvci.ps1. Written for Windows PowerShell 5.1, which every runner already has.
Set-StrictMode -Version 2.0

$script:OnWindows = [IO.Path]::DirectorySeparatorChar -eq '\'
$script:TimeoutExitCode = 124

function Resolve-WorkspacePath {
    # Relative paths are relative to the workspace, or to the current directory outside GitHub Actions.
    param([Parameter(Mandatory)][string]$Path)
    # The actions always put the workspace in front, so '\source' meant a folder in it.
    if ($script:OnWindows -and $Path -match '^[\\/](?![\\/])') { $Path = $Path.Substring(1) }
    if (-not [IO.Path]::IsPathRooted($Path)) {
        $root = if ($env:GITHUB_WORKSPACE) { $env:GITHUB_WORKSPACE } else { (Get-Location).ProviderPath }
        $Path = Join-Path $root $Path
    }
    [IO.Path]::GetFullPath($Path)
}

function ConvertTo-CommandLine {
    # .NET Framework takes one argument string, so quote by the rules Windows programs use to split it.
    param([string[]]$Arguments)
    $quoted = foreach ($argument in $Arguments) {
        if ($argument -ne '' -and $argument -notmatch '[\s"]') {
            $argument
        } else {
            # Backslashes are only special in front of a quote.
            $escaped = $argument -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1'
            '"' + $escaped + '"'
        }
    }
    $quoted -join ' '
}

function Stop-ProcessTree {
    param([Diagnostics.Process]$Process)
    if ($Process.HasExited) { return }
    try {
        if ($script:OnWindows) {
            & taskkill.exe /PID $Process.Id /T /F 2>&1 | Out-Null
        } else {
            $Process.Kill($true)
        }
        $Process.WaitForExit(10000) | Out-Null
    } catch {
        Write-Host "Could not stop process $($Process.Id): $_"
    }
}

function Invoke-ProcessWithTimeout {
    # Runs a program, shows its output as it arrives, and stops it at the time limit.
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory)][double]$TimeoutSeconds,
        # Called about every 5 s. The program is stopped when it returns true.
        [scriptblock]$StopWhen
    )
    $startInfo = New-Object Diagnostics.ProcessStartInfo
    $startInfo.FileName = $FilePath
    $startInfo.Arguments = ConvertTo-CommandLine $Arguments
    $startInfo.UseShellExecute = $false
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $lines = New-Object Collections.Generic.List[string]
    $timedOut = $false
    $stopped = $false
    $nextCheck = 5
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $process = [Diagnostics.Process]::Start($startInfo)
    try {
        $readers = @($process.StandardOutput, $process.StandardError)
        $pending = @($readers[0].ReadLineAsync(), $readers[1].ReadLineAsync())
        $exitedAt = $null
        while ($pending[0] -or $pending[1]) {
            $gotLine = $false
            foreach ($i in 0, 1) {
                if ($pending[$i] -and $pending[$i].IsCompleted) {
                    $line = $pending[$i].Result
                    if ($null -eq $line) {
                        $pending[$i] = $null
                    } else {
                        $gotLine = $true
                        $lines.Add($line)
                        Write-Host $line
                        $pending[$i] = $readers[$i].ReadLineAsync()
                    }
                }
            }
            if ($gotLine) { continue }
            if ($process.HasExited) {
                # LabVIEW outlives LabVIEWCLI and may hold on to its output, so do not wait for the end of it.
                if ($null -eq $exitedAt) { $exitedAt = $clock.Elapsed.TotalSeconds }
                if ($clock.Elapsed.TotalSeconds - $exitedAt -gt 2) { break }
            } elseif ($clock.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
                $timedOut = $true
                break
            } elseif ($StopWhen -and $clock.Elapsed.TotalSeconds -ge $nextCheck) {
                $nextCheck = $clock.Elapsed.TotalSeconds + 5
                if (& $StopWhen) {
                    $stopped = $true
                    break
                }
            }
            Start-Sleep -Milliseconds 50
        }
        # A program can close its output and keep running.
        if (-not $timedOut -and -not $stopped -and -not $process.HasExited) {
            $left = [Math]::Max(0, $TimeoutSeconds - $clock.Elapsed.TotalSeconds)
            $timedOut = -not $process.WaitForExit([int][Math]::Min([int]::MaxValue, $left * 1000))
        }
    } finally {
        # Also reached when the job is cancelled.
        Stop-ProcessTree $process
    }
    [pscustomobject]@{
        ExitCode        = if ($timedOut) { $script:TimeoutExitCode } elseif ($stopped) { 1 } else { $process.ExitCode }
        TimedOut        = $timedOut
        Stopped         = $stopped
        Output          = $lines.ToArray()
        DurationSeconds = [Math]::Round($clock.Elapsed.TotalSeconds, 1)
    }
}

function Get-LabVIEWYear {
    # 2020 for ...\LabVIEW 2020\LabVIEW.exe, 2026 for LabVIEW-2026-64 on Linux, or 0 when unknown.
    param([string]$LabVIEWPath)
    if (-not $LabVIEWPath) { return 0 }
    if (Test-Path -LiteralPath $LabVIEWPath -PathType Leaf) {
        $major = [Diagnostics.FileVersionInfo]::GetVersionInfo($LabVIEWPath).FileMajorPart
        if ($major -ge 9 -and $major -lt 100) { return 2000 + $major }
    }
    if ($LabVIEWPath -match 'LabVIEW[ -](\d{4})') { return [int]$Matches[1] }
    0
}

function Test-UseHeadless {
    # NI added headless mode in LabVIEW 2026 Q1.
    param([ValidateSet('auto', 'always', 'never')][string]$Mode, [int]$Year)
    switch ($Mode) {
        'always' { $true }
        'never' { $false }
        default { $Year -eq 0 -or $Year -ge 2026 }
    }
}

function Find-LabVIEWCLI {
    if ($env:LVCI_LABVIEWCLI) { return $env:LVCI_LABVIEWCLI }
    $command = Get-Command LabVIEWCLI -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Path }
    foreach ($root in ${env:ProgramFiles(x86)}, $env:ProgramFiles) {
        if (-not $root) { continue }
        $path = Join-Path $root 'National Instruments\Shared\LabVIEW CLI\LabVIEWCLI.exe'
        if (Test-Path -LiteralPath $path) { return $path }
    }
    throw 'LabVIEWCLI was not found. Install NI LabVIEW Command Line Interface, or set LVCI_LABVIEWCLI to its path.'
}

function Get-LabVIEWProcess {
    # Only the LabVIEW this job uses; another version may be running beside it.
    param([string]$LabVIEWPath)
    Get-Process -Name LabVIEW -ErrorAction SilentlyContinue |
        Where-Object { -not $LabVIEWPath -or $_.Path -eq $LabVIEWPath }
}

function Stop-LabVIEW {
    # Outside CI, only stops what started after $Since, so a developer's open LabVIEW is left alone.
    param([string]$LabVIEWPath, [switch]$IncludeVIPM, [datetime]$Since)
    $processes = @(Get-LabVIEWProcess $LabVIEWPath)
    if ($IncludeVIPM) {
        $processes += @(Get-Process -Name 'VI Package Manager', 'VIPM Service', 'vipm' -ErrorAction SilentlyContinue)
    }
    foreach ($process in $processes) {
        try {
            if ($env:GITHUB_ACTIONS -ne 'true' -and $process.StartTime -lt $Since) {
                Write-Host "Left $($process.ProcessName) ($($process.Id)) running: it was open before lvci started."
                continue
            }
            # The title often names the dialog that LabVIEW was waiting on.
            Write-Host "Stopping $($process.ProcessName) ($($process.Id)), window title: '$($process.MainWindowTitle)'"
            $process | Stop-Process -Force
        } catch {
            Write-Host "Could not stop $($process.ProcessName) ($($process.Id)): $_"
        }
    }
}

function Test-LabVIEWErrorReport {
    # LabVIEW writes these when it crashes, but also for some internal warnings that it survives.
    param([datetime]$Since)
    $folder = $env:LVCI_ERROR_REPORTS
    if (-not $folder) { $folder = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'LabVIEW Data/LVInternalReports' }
    if (-not (Test-Path -LiteralPath $folder)) { return $false }
    [bool](Get-ChildItem -LiteralPath $folder -Recurse -Filter *.dmp -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -ge $Since } | Select-Object -First 1)
}

function New-CrashWatch {
    # Returns a check for Invoke-ProcessWithTimeout. After a crash LabVIEW 2020 can stay open and never answer again.
    # That is assumed when it has written an error report and then does not use the processor for $IdleSeconds.
    param([string]$LabVIEWPath, [datetime]$Since, [double]$IdleSeconds = 60)
    $state = @{ cpu = -1.0; changed = [DateTime]::UtcNow }
    {
        $processes = @(Get-LabVIEWProcess $LabVIEWPath)
        $cpu = 0.0
        foreach ($process in $processes) { $cpu += $process.TotalProcessorTime.TotalSeconds }
        $now = [DateTime]::UtcNow
        # Waiting threads still use a little.
        if ($processes.Count -eq 0 -or [Math]::Abs($cpu - $state.cpu) -gt 0.3) {
            $state.cpu = $cpu
            $state.changed = $now
            return $false
        }
        ($now - $state.changed).TotalSeconds -ge $IdleSeconds -and (Test-LabVIEWErrorReport $Since)
    }.GetNewClosure()
}

function Get-TestClass {
    # The LUnit test classes in a project or folder, in the order of the project.
    param([Parameter(Mandatory)][string]$Path)
    if ([IO.Path]::GetExtension($Path) -eq '.lvproj') {
        $xml = New-Object Xml.XmlDocument
        $xml.XmlResolver = $null
        $xml.Load($Path)
        $files = @(foreach ($item in $xml.SelectNodes("//Item[@Type='LVClass'][not(ancestor::Item[@Type='Dependencies'])]")) {
                $url = $item.GetAttribute('URL')
                # A URL starts at the project file itself, so ../a.lvclass is next to it. In vi.lib it is /<vilib>/...
                if ($url -and $url -notlike '/<*') { [IO.Path]::GetFullPath((Join-Path $Path $url)) }
            })
    } elseif (Test-Path -LiteralPath $Path -PathType Container) {
        $files = @(Get-ChildItem -LiteralPath $Path -Recurse -Filter *.lvclass | Sort-Object FullName | ForEach-Object { $_.FullName })
    } else {
        return
    }
    $classes = @(foreach ($file in $files | Select-Object -Unique) {
            if (-not (Test-Path -LiteralPath $file)) { continue }
            $text = [IO.File]::ReadAllText($file)
            $parent = if ($text -match '<Item Name="([^"]+)" Type="Parent"') { $Matches[1] -replace '^.*:' } else { '' }
            [pscustomobject]@{
                path   = $file
                name   = [IO.Path]::GetFileName($file)
                parent = $parent
                # Test Case.lvclass, and classes like Parameterized Test Case.lvclass
                isTest = $parent -like '*Test Case.lvclass' -or $text -match '(?i)<Item Name="test[^"]*" Type="VI"'
            }
        })
    # A class can also inherit all its tests from another test class.
    do {
        $names = @($classes | Where-Object { $_.isTest } | ForEach-Object { $_.name })
        $more = @($classes | Where-Object { -not $_.isTest -and $names -contains $_.parent })
        foreach ($class in $more) { $class.isTest = $true }
    } while ($more)
    $classes | Where-Object { $_.isTest } | ForEach-Object { $_.path }
}

function Merge-JUnitReport {
    # Puts the test suites of all reports into one.
    param([Parameter(Mandatory)][string[]]$Path, [Parameter(Mandatory)][string]$Destination)
    $merged = New-Object Xml.XmlDocument
    $root = $merged.AppendChild($merged.CreateElement('testsuites'))
    $sums = @{}
    foreach ($file in $Path) {
        $xml = New-Object Xml.XmlDocument
        $xml.XmlResolver = $null
        $xml.Load($file)
        $source = $xml.DocumentElement
        $suites = @(if ($source.LocalName -eq 'testsuite') { $source } else { $source.SelectNodes('testsuite') })
        foreach ($suite in $suites) { [void]$root.AppendChild($merged.ImportNode($suite, $true)) }
        foreach ($name in 'tests', 'failures', 'errors', 'skipped', 'time') {
            $number = 0.0
            if ([double]::TryParse($source.GetAttribute($name), 'Float', [Globalization.CultureInfo]::InvariantCulture, [ref]$number)) {
                $sums[$name] = $number + $(if ($sums.ContainsKey($name)) { $sums[$name] } else { 0 })
            }
        }
    }
    foreach ($name in $sums.Keys) { $root.SetAttribute($name, $sums[$name].ToString([Globalization.CultureInfo]::InvariantCulture)) }
    $merged.Save($Destination)
}

function Invoke-LUnit {
    # Runs all tests together. Only if LabVIEW crashes on the way, runs the test classes one at a time instead: LabVIEW
    # then has less to load and compile at once, and gets through.
    param([Parameter(Mandatory)][hashtable]$Common, [string]$Path, [string]$ReportPath, [string]$TestRunners = '1', [string]$ClearIndex = 'TRUE')
    $started = Get-Date
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $result = Invoke-LabVIEWOperation @Common -Operation LUnit -StopOnCrash -Arguments @('-ProjectPath', $Path, '-TestRunners', $TestRunners, '-ReportPath', $ReportPath, '-ClearIndex', $ClearIndex)
    if ($result.success -or $result.timedOut -or (Test-Path -LiteralPath $ReportPath)) { return $result }
    if (-not $result.crashed -and -not (Test-LabVIEWErrorReport $started)) { return $result }
    $classes = @(Get-TestClass $Path)
    if ($classes.Count -lt 2) {
        Write-Host "Found $($classes.Count) test classes in $Path, so there is no smaller part to run."
        return $result
    }

    Write-CIMessage warning "LabVIEW crashed while it ran all tests together, so the $($classes.Count) test classes are now run one at a time."
    Stop-LabVIEW -LabVIEWPath $Common.LabVIEWPath -Since $started
    $folder = Join-Path $Common.LogDirectory ('classes-{0:yyyyMMdd-HHmmss-fff}' -f $started)
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $reports = @()
    foreach ($class in $classes) {
        $name = [IO.Path]::GetFileName($class)
        $report = Join-Path $folder "$($reports.Count + 1).xml"
        foreach ($attempt in 1, 2) {
            $settings = $Common.Clone()
            # The time limit is for all of it.
            $settings.TimeoutMinutes = [Math]::Round([Math]::Max(0.1, $Common.TimeoutMinutes - $clock.Elapsed.TotalMinutes), 1)
            $begin = Get-Date
            $result = Invoke-LabVIEWOperation @settings -Operation LUnit -StopOnCrash -Arguments @('-ProjectPath', $class, '-TestRunners', $TestRunners, '-ReportPath', $report, '-ClearIndex', $ClearIndex)
            Add-TestReport $result $report
            $crashed = -not $result.success -and -not $result.timedOut -and -not (Test-Path -LiteralPath $report) -and
                ($result.crashed -or (Test-LabVIEWErrorReport $begin))
            if (-not $crashed -or $attempt -eq 2) { break }
            # LabVIEW can also give up after many classes. A new one gets one more try.
            Write-CIMessage warning "LabVIEW crashed while it ran $name, which is now tried once more with a new LabVIEW."
            Stop-LabVIEW -LabVIEWPath $Common.LabVIEWPath -Since $started
        }
        if (-not $result.success) {
            $result.error = "${name}: $($result.error)"
            break
        }
        $reports += $report
    }
    if ($result.success) { Merge-JUnitReport $reports $ReportPath }
    $result.durationSeconds = [Math]::Round($clock.Elapsed.TotalSeconds, 1)
    $result.startedAt = $started.ToUniversalTime().ToString('o')
    $result
}

function Get-ReportedPath {
    # The files that LabVIEWCLI says it wrote, with the given extension.
    param([string[]]$Output, [Parameter(Mandatory)][string]$Extension)
    $start = 0
    for ($i = 0; $i -lt $Output.Count; $i++) {
        if ($Output[$i] -like 'Operation output:*') { $start = $i }
    }
    $root = if ($script:OnWindows) { '(?:[A-Za-z]:\\|\\\\)' } else { '/' }
    $pattern = $root + '[^"<>|*?]*\.' + [regex]::Escape($Extension.TrimStart('.')) + '(?![\w.])'
    for ($i = $start; $i -lt $Output.Count; $i++) {
        foreach ($part in $Output[$i] -split '\s{2,}') {
            if ($part -match $pattern) { $Matches[0] }
        }
    }
}

function Get-JUnitSummary {
    param([Parameter(Mandatory)][string]$Path)
    $xml = New-Object Xml.XmlDocument
    $xml.Load($Path)
    [pscustomobject]@{
        total   = $xml.SelectNodes('//testcase').Count
        failed  = $xml.SelectNodes('//testcase[failure or error]').Count
        skipped = $xml.SelectNodes('//testcase[skipped]').Count
    }
}

function Write-GitHubOutput {
    param([string]$Name, [string]$Value)
    if (-not $env:GITHUB_OUTPUT) { return }
    # Out-File would add a byte order mark in Windows PowerShell.
    [IO.File]::AppendAllText($env:GITHUB_OUTPUT, "$Name=$Value`n", (New-Object Text.UTF8Encoding $false))
}

function Write-CIMessage {
    param([ValidateSet('error', 'warning')][string]$Level, [string]$Message)
    if ($env:GITHUB_ACTIONS -eq 'true') {
        $escaped = $Message.Replace('%', '%25').Replace("`r", '%0D').Replace("`n", '%0A')
        Write-Host "::$Level title=lvci::$escaped"
    } else {
        Write-Host "${Level}: $Message"
    }
}

function Invoke-LabVIEWOperation {
    # Runs one LabVIEWCLI operation and returns the result that lvci saves as JSON.
    param(
        [Parameter(Mandatory)][string]$Operation,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory)][double]$TimeoutMinutes,
        [string]$LabVIEWPath,
        [string]$PortNumber,
        [string]$Headless = 'auto',
        [string]$Verbosity = 'Default',
        [Parameter(Mandatory)][string]$LogDirectory,
        [int[]]$SuccessExitCodes = @(0),
        [switch]$UsesVIPM,
        # Stops when LabVIEW has crashed but stays open, instead of waiting for the time limit.
        [switch]$StopOnCrash
    )
    $year = Get-LabVIEWYear $LabVIEWPath
    New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null
    $started = Get-Date
    $name = '{0}-{1:yyyyMMdd-HHmmss-fff}' -f $Operation, $started
    $logPath = Join-Path $LogDirectory "$name.log"

    $all = @('-OperationName', $Operation) + $Arguments
    if ($LabVIEWPath) { $all += @('-LabVIEWPath', $LabVIEWPath) }
    if ($PortNumber) { $all += @('-PortNumber', $PortNumber) }
    $all += @('-LogFilePath', $logPath, '-LogToConsole', 'true', '-Verbosity', $Verbosity)
    if (Test-UseHeadless $Headless $year) { $all += '-Headless' }

    $result = [ordered]@{
        schema          = 1
        operation       = $Operation
        success         = $false
        exitCode        = 1
        timedOut        = $false
        crashed         = $false
        startedAt       = $started.ToUniversalTime().ToString('o')
        durationSeconds = 0
        labviewYear     = $year
        artifactPath    = ''
        tests           = $null
        logPath         = $logPath
        resultPath      = Join-Path $LogDirectory "$name.json"
        error           = ''
        output          = @()
    }

    try {
        $cli = Find-LabVIEWCLI
        $shown = $all.Clone()
        for ($i = 1; $i -lt $shown.Count; $i++) {
            if ($shown[$i - 1] -like '-*Password') { $shown[$i] = '***' }
        }
        Write-Host "Running: LabVIEWCLI $(ConvertTo-CommandLine $shown)"
        Write-Host "Time limit: $TimeoutMinutes min"
        $run = Invoke-ProcessWithTimeout -FilePath $cli -Arguments $all -TimeoutSeconds ($TimeoutMinutes * 60) `
            -StopWhen $(if ($StopOnCrash) { New-CrashWatch $LabVIEWPath $started })
        $result.exitCode = $run.ExitCode
        $result.timedOut = $run.TimedOut
        $result.durationSeconds = $run.DurationSeconds
        $result.output = $run.Output
        if ($run.TimedOut) {
            $result.error = "$Operation did not finish within $TimeoutMinutes min, so LabVIEW was closed."
            Stop-LabVIEW -LabVIEWPath $LabVIEWPath -IncludeVIPM:$UsesVIPM -Since $started
        } elseif ($run.Stopped) {
            $result.crashed = $true
            $result.error = "LabVIEW crashed during $Operation and did not answer any more, so it was closed."
            Stop-LabVIEW -LabVIEWPath $LabVIEWPath -Since $started
        } elseif ($SuccessExitCodes -notcontains $run.ExitCode) {
            $result.error = "$Operation failed with exit code $($run.ExitCode)."
        } else {
            $result.success = $true
        }
    } catch {
        $result.error = "$_"
    }
    $result
}

function Set-ResultError {
    # For an operation that reported success without doing its job.
    param($Result, [string]$Message)
    $Result.success = $false
    $Result.error = $Message
    if ($Result.exitCode -eq 0) { $Result.exitCode = 1 }
}

function Add-Artifact {
    # Finds the built file. Without -Required, a build that reports no such file still succeeds.
    param($Result, [string]$Extension, [switch]$Required)
    if (-not $Result.success) { return }
    $path = @(Get-ReportedPath $Result.output $Extension) | Select-Object -Last 1
    if (-not $path) {
        $message = "$($Result.operation) succeeded but did not report a .$($Extension.TrimStart('.')) file."
        if ($Required) { Set-ResultError $Result $message } else { Write-Host $message }
    } elseif (-not (Test-Path -LiteralPath $path)) {
        Set-ResultError $Result "$($Result.operation) reported $path, but that file does not exist."
    } else {
        $Result.artifactPath = $path
    }
}

function Add-TestReport {
    # Failed tests do not fail the operation: the test reporter decides that.
    param($Result, [string]$ReportPath)
    if (-not $Result.success) { return }
    if (-not (Test-Path -LiteralPath $ReportPath)) {
        Set-ResultError $Result "$($Result.operation) succeeded but wrote no report to $ReportPath."
        return
    }
    try {
        $Result.tests = Get-JUnitSummary $ReportPath
    } catch {
        Set-ResultError $Result "The test report $ReportPath could not be read: $($_.Exception.Message)"
    }
}

function Complete-Result {
    # Saves the JSON file, sets the step outputs and prints the outcome.
    param($Result, [switch]$WarnOnly)
    $json = $Result | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText($Result.resultPath, $json, (New-Object Text.UTF8Encoding $false))
    Write-GitHubOutput 'result-path' $Result.resultPath
    Write-GitHubOutput 'artifact-path' $Result.artifactPath

    if ($Result.tests) {
        Write-Host "Tests: $($Result.tests.total) run, $($Result.tests.failed) failed, $($Result.tests.skipped) skipped"
        if ($Result.tests.total -eq 0) { Write-CIMessage warning 'The test report contains no tests.' }
    }
    if ($Result.artifactPath) { Write-Host "Built: $($Result.artifactPath)" }
    Write-Host "Result: $($Result.resultPath)"
    if ($Result.success) {
        Write-Host "$($Result.operation) finished in $($Result.durationSeconds) s"
        return
    }
    if (Test-Path -LiteralPath $Result.logPath) {
        if ($Result.timedOut) {
            # LabVIEWCLI shows its log only when the operation is done, so nothing of it has been printed yet.
            Write-Host "Log file $($Result.logPath):"
            $log = Get-Content -LiteralPath $Result.logPath
        } else {
            Write-Host "Last lines of $($Result.logPath):"
            $log = Get-Content -LiteralPath $Result.logPath -Tail 40
        }
        $log | ForEach-Object { Write-Host "  $_" }
    }
    Write-CIMessage $(if ($WarnOnly) { 'warning' } else { 'error' }) $Result.error
}

Export-ModuleMember -Function *
