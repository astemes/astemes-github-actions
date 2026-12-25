# One job at a time on this machine. A machine has one runner service per repo,
# and two of them could otherwise start LabVIEW at the same moment.
#
# The lock is a file with the process id and start time of the runner process
# that holds it, so a job that was killed does not block the next one.

function Get-LockOwner([string]$File) {
    if (-not (Test-Path $File)) { return }
    $id, $started = (Get-Content $File -Raw).Trim() -split ' '
    $process = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($process -and [string]$process.StartTime.Ticks -eq $started) { $process }
}

function Enter-JobLock([string]$File, [int]$OwnerId, [int]$PollSeconds = 2) {
    $start = (Get-Process -Id $OwnerId).StartTime.Ticks
    # Held only while looking at the file, so two waiting jobs cannot both take it.
    $guard = [Threading.Mutex]::new($false, 'Global\ci-job-lock')
    $waiting = $false
    try {
        while ($true) {
            try { [void]$guard.WaitOne() } catch [Threading.AbandonedMutexException] { $null = $_ }
            try {
                $owner = Get-LockOwner $File
                if (-not $owner -or $owner.Id -eq $OwnerId) {
                    Set-Content $File "$OwnerId $start"
                    return
                }
            } finally { $guard.ReleaseMutex() }
            if (-not $waiting) { Write-Host 'Waiting for a job from another repo on this machine.'; $waiting = $true }
            Start-Sleep -Seconds $PollSeconds
        }
    } finally { $guard.Dispose() }
}

function Exit-JobLock([string]$File, [int]$OwnerId) {
    $owner = Get-LockOwner $File
    if ($owner -and $owner.Id -eq $OwnerId) { Remove-Item $File -Force }
}

function Get-WorkerId {
    # The runner's worker process lives exactly as long as the job. Hooks run somewhere below it.
    $id = $PID
    while ($id) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
        if (-not $process) { break }
        if ($process.Name -eq 'Runner.Worker.exe') { return $id }
        $id = $process.ParentProcessId
    }
    throw 'The job lock only works inside a GitHub Actions job.'
}
