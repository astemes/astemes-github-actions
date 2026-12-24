# Last step before the disk is frozen: stop the runners and remove what jobs must not find.
$ErrorActionPreference = 'Stop'
Get-Service 'actions.runner.*' | Stop-Service -Force
Remove-Item C:\ci\payload -Recurse -Force
# Hold the password and the Windows key.
Remove-Item C:\Windows\Panther\unattend.xml, C:\Windows\Panther\unattend-original.xml -Force -ErrorAction SilentlyContinue
Remove-Item "$env:TEMP\*" -Recurse -Force -ErrorAction SilentlyContinue
