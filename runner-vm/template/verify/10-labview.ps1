# Starts each LabVIEW through LabVIEWCLI and lets it compile a small library of its own.
$ErrorActionPreference = 'Stop'
$cli = "${env:ProgramFiles(x86)}\National Instruments\Shared\LabVIEW CLI\LabVIEWCLI.exe"
foreach ($lv in (Get-Content C:\ci\config.json -Raw | ConvertFrom-Json).labview) {
    $root = if ($lv.bitness -eq 32) { ${env:ProgramFiles(x86)} } else { $env:ProgramFiles }
    $folder = "$root\National Instruments\LabVIEW $($lv.year)"
    $copy = "$env:TEMP\verify-$($lv.year)-$($lv.bitness)"
    [void](New-Item -ItemType Directory -Force $copy)
    Copy-Item "$folder\vi.lib\Utility\error.llb" $copy
    $common = @('-LabVIEWPath', "$folder\LabVIEW.exe", '-PortNumber', $lv.port)
    if ($lv.year -ge 2026) { $common += '-Headless' }
    & $cli -OperationName MassCompile -DirectoryToCompile $copy @common
    if ($LASTEXITCODE) { throw "LabVIEW $($lv.year) could not compile a VI (exit code $LASTEXITCODE)." }
    & $cli -OperationName CloseLabVIEW @common
}
