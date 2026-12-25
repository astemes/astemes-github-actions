$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\job-lock.ps1"
Exit-JobLock C:\ci\job.lock (Get-WorkerId)
