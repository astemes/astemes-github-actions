<#
.SYNOPSIS
Runs LabVIEW build and test tasks with a time limit and a checked result.

.DESCRIPTION
lvci.ps1 test  -Path tests -ReportPath logs\LUnit.xml
lvci.ps1 build -Path source\My.lvproj -BuildSpec Package -Version 1.2.3 -ArtifactType nipkg -RequireArtifact
lvci.ps1 vip   -Path source\My.vipb -LabVIEWVersion 20.0 -Version 1.2.3
lvci.ps1 run   -Operation MassCompile -OperationArguments '-DirectoryToCompile', 'C:\source'
lvci.ps1 close

Exits with 0 on success, 124 at the time limit, and otherwise with the exit code of LabVIEWCLI, or 1.
See README.md in this folder.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)][ValidateSet('test', 'build', 'vip', 'run', 'close')][string]$Command,

    # test, build, vip: the project, folder or .vipb, relative to the workspace
    [string]$Path,

    # test
    [string]$ReportPath = 'logs/LabVIEWCLI_LUnit.xml',
    [int]$TestRunners = 1,
    [ValidateSet('true', 'false')][string]$ClearIndex = 'true',

    # build
    [string]$BuildSpec,
    [string]$Target = 'My Computer',
    [string]$ArtifactType = 'nipkg',
    [switch]$RequireArtifact,

    # build, vip
    [string]$Version,

    # vip: the version to build for, such as 20.0
    [string]$LabVIEWVersion,

    # run, or build to choose between ExecuteBuildSpec and ExecuteVersionedBuildSpec
    [string]$Operation,
    [string[]]$OperationArguments = @(),
    # Exit codes of LabVIEWCLI that count as success. lvci still exits with the same code.
    [int[]]$SuccessExitCodes = @(0),

    # All commands: report a failure as a warning and exit with 0.
    [switch]$WarnOnly,

    # All commands. 0 means the default of the command.
    [double]$TimeoutMinutes = 0,
    [string]$LabVIEWPath = $env:LabVIEWPath,
    [string]$PortNumber = $env:LabVIEWPort,
    [ValidateSet('auto', 'always', 'never')][string]$Headless = 'auto',
    [ValidateSet('Minimal', 'Default', 'Detailed', 'Diagnostic')][string]$Verbosity = 'Default',
    [string]$LogDirectory
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lvci.psm1') -Force -DisableNameChecking

function Assert-Option([string]$Name, [string]$Value) {
    if (-not $Value) {
        Write-CIMessage error "'lvci $Command' needs -$Name."
        exit 1
    }
}

if ($TimeoutMinutes -le 0) {
    # LVCI_TIMEOUT_MINUTES lets a slow VM raise the limits without changing any workflow.
    $TimeoutMinutes = if ($env:LVCI_TIMEOUT_MINUTES) {
        [double]::Parse($env:LVCI_TIMEOUT_MINUTES, [Globalization.CultureInfo]::InvariantCulture)
    } else {
        @{ test = 60; build = 120; vip = 60; run = 120; close = 2 }[$Command]
    }
}
if (-not $LogDirectory) {
    $temp = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [IO.Path]::GetTempPath() }
    $LogDirectory = Join-Path $temp 'lvci'
}
$common = @{
    TimeoutMinutes = $TimeoutMinutes
    LabVIEWPath    = $LabVIEWPath
    PortNumber     = $PortNumber
    Headless       = $Headless
    Verbosity      = $Verbosity
    LogDirectory   = $LogDirectory
}

switch ($Command) {
    'test' {
        Assert-Option Path $Path
        $report = Resolve-WorkspacePath $ReportPath
        New-Item -ItemType Directory -Force -Path (Split-Path $report -Parent) | Out-Null
        # An old report must not pass for the result of this run.
        if (Test-Path -LiteralPath $report) { Remove-Item -LiteralPath $report -Force }
        $result = Invoke-LabVIEWOperation @common -Operation LUnit -Arguments @(
            '-ProjectPath', (Resolve-WorkspacePath $Path)
            '-TestRunners', "$TestRunners"
            '-ReportPath', $report
            '-ClearIndex', $ClearIndex.ToUpperInvariant()
        )
        Add-TestReport $result $report
    }
    'build' {
        Assert-Option Path $Path
        Assert-Option BuildSpec $BuildSpec
        if (-not $Operation) {
            $Operation = if ($Version) { 'ExecuteVersionedBuildSpec' } else { 'ExecuteBuildSpec' }
        }
        $arguments = @(
            '-ProjectPath', (Resolve-WorkspacePath $Path)
            '-TargetName', $Target
            '-BuildSpecName', $BuildSpec
        )
        if ($Version) { $arguments += @('-Version', $Version) }
        $result = Invoke-LabVIEWOperation @common -Operation $Operation -Arguments $arguments
        Add-Artifact $result $ArtifactType -Required:$RequireArtifact
    }
    'vip' {
        Assert-Option Path $Path
        Assert-Option LabVIEWVersion $LabVIEWVersion
        $arguments = @(
            '-VIPBPath', (Resolve-WorkspacePath $Path)
            '-LabVIEWVersion', $LabVIEWVersion
        )
        if ($Version) { $arguments += @('-Version', $Version) }
        $result = Invoke-LabVIEWOperation @common -Operation BuildVIP -Arguments $arguments -UsesVIPM
        Add-Artifact $result vip -Required
    }
    'run' {
        Assert-Option Operation $Operation
        $result = Invoke-LabVIEWOperation @common -Operation $Operation -Arguments $OperationArguments -SuccessExitCodes $SuccessExitCodes
    }
    'close' {
        # LabVIEWCLI would start LabVIEW just to close it.
        if (-not (Get-LabVIEWProcess $LabVIEWPath)) {
            Write-Host 'LabVIEW is not running.'
            exit 0
        }
        $result = Invoke-LabVIEWOperation @common -Operation CloseLabVIEW
        if ($result.timedOut -and -not (Get-LabVIEWProcess $LabVIEWPath)) {
            Write-CIMessage warning 'LabVIEW did not close when asked, so it was stopped.'
            $result.success = $true
            $result.exitCode = 0
            $result.error = ''
        }
    }
}

Complete-Result $result -WarnOnly:$WarnOnly
if ($WarnOnly) { exit 0 }
exit $result.exitCode
