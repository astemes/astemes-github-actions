$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\job-lock.ps1"
Enter-JobLock C:\ci\job.lock (Get-WorkerId)
