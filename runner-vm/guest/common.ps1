# Shared by the scripts that run inside the machine.

function Get-CiConfig { Get-Content C:\ci\config.json -Raw | ConvertFrom-Json }

function Invoke-Native([string]$File, [string[]]$Arguments, [int[]]$Allow = @(0)) {
    # Runs a program, shows its output and fails on an unexpected exit code.
    # Returns the exit code only when the caller allows more than one.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 0
    & $File @Arguments 2>&1 | ForEach-Object { Write-Host "  $_" }
    $code = $global:LASTEXITCODE
    if ($Allow -notcontains $code) { throw "$(Split-Path $File -Leaf) $($Arguments -join ' ') failed with exit code $code." }
    if ($Allow.Count -gt 1) { $code }
}

function Set-MachineVariable([string]$Name, [string]$Value) {
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Machine')
    Set-Item "env:$Name" $Value
}

function Add-MachinePath([string]$Folder) {
    $path = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    if (($path -split ';') -notcontains $Folder) { Set-MachineVariable Path "$($path.TrimEnd(';'));$Folder" }
}

function Get-LabVIEWPath($LabVIEW) {
    $root = if ($LabVIEW.bitness -eq 32) { ${env:ProgramFiles(x86)} } else { $env:ProgramFiles }
    "$root\National Instruments\LabVIEW $($LabVIEW.year)\LabVIEW.exe"
}

function Set-IniValue([string]$Path, [string]$Section, [Collections.IDictionary]$Values) {
    # Changes the given keys and keeps every other line. Expects a file with one section, as LabVIEW writes it.
    $lines = @(if (Test-Path $Path) { Get-Content $Path | Where-Object { $_.Trim() -and $_.Trim() -ne "[$Section]" } })
    $kept = $lines | Where-Object { -not $Values.Contains(($_ -split '=', 2)[0].Trim()) }
    $new = foreach ($key in $Values.Keys) { "$key=$($Values[$key])" }
    @("[$Section]") + @($kept | Where-Object { $_ }) + @($new) | Set-Content $Path -Encoding Default
}
