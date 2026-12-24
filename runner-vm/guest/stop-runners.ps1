# Stops the runners if no job is running. Returns whether they are stopped.
$ErrorActionPreference = 'Stop'
if (Get-Process Runner.Worker -ErrorAction SilentlyContinue) { return $false }
Get-Service 'actions.runner.*' | Stop-Service -Force
return $true
