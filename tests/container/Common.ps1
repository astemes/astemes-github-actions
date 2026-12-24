$LV = 'C:\Program Files\National Instruments\LabVIEW 2026'
New-Item -ItemType Directory -Force C:\ws\out | Out-Null
# Runs LabVIEWCLI with a time limit and prints how long it took.
function Invoke-Cli([string]$Label, [string]$Arguments, [int]$TimeoutSeconds = 600) {
  "--- $Label : LabVIEWCLI $Arguments"
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $log = "C:\ws\out\$($Label -replace '\W','_').log"
  $p = Start-Process 'C:\Program Files (x86)\National Instruments\Shared\LabVIEW CLI\LabVIEWCLI.exe' "$Arguments -LabVIEWPath `"$LV\LabVIEW.exe`" -LogToConsole true -Headless" -PassThru -NoNewWindow -RedirectStandardOutput $log
  $null = $p.Handle
  $done = $p.WaitForExit($TimeoutSeconds * 1000)
  if (-not $done) { $p.Kill(); 'TIMED OUT' }
  Get-Content $log
  "TIMING $Label $([int]$sw.Elapsed.TotalSeconds) s, exit code $(if ($done) { $p.ExitCode })"
}
