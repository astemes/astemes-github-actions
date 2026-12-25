# Shows the unit test result of a commit on the GitHub release made from it.
#
#   -Record        called by the LUnit actions. Saves the result as a commit status, then updates
#                  the releases that were already made from the commit.
#   -ReleaseId     called by releaseFile. Writes the results saved so far on the release.
#
# Tests and release run in separate workflows, in either order. The commit status is what they share:
# whichever finishes last finds the other one's result.
#
# This is information only and must never stop or fail a test run or a release, so every problem ends
# as a warning and the exit code is always 0.
#
# Keep this file ASCII only: Windows PowerShell reads files without a byte order mark as ANSI.
[CmdletBinding()]
param(
  [Parameter(ParameterSetName = 'Record', Mandatory)] [switch] $Record,
  [Parameter(ParameterSetName = 'Record')] [string] $ReportPath,
  [Parameter(ParameterSetName = 'Record')] [string] $Project,
  [Parameter(ParameterSetName = 'Record')] [string] $FailOnError = 'true',

  [Parameter(ParameterSetName = 'Release', Mandatory)] [string] $ReleaseId
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$contextPrefix = 'LUnit Tests'
$startMark = '<!-- unit-test-result:start -->'
$endMark = '<!-- unit-test-result:end -->'
$repoUrl = "$env:GITHUB_API_URL/repos/$env:GITHUB_REPOSITORY"
$sha = $env:GITHUB_SHA

function Invoke-GitHub([string] $Method, [string] $Path, $Body) {
  $request = @{
    Method      = $Method
    Uri         = "$repoUrl/$Path"
    Headers     = @{ Authorization = "Bearer $env:GITHUB_TOKEN"; Accept = 'application/vnd.github+json' }
    TimeoutSec  = 30
    ErrorAction = 'Stop'
  }
  if ($null -ne $Body) {
    $request.ContentType = 'application/json; charset=utf-8'
    $request.Body = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json $Body))
  }
  Invoke-RestMethod @request
}

# Counts like the test reporter does: a test with a failure or an error has failed.
function Get-TestResult([string] $Path) {
  if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $null }
  $xml = New-Object Xml.XmlDocument
  $xml.XmlResolver = $null
  $xml.Load((Resolve-Path -LiteralPath $Path).ProviderPath)
  $total = $xml.SelectNodes('//testcase').Count
  $failed = $xml.SelectNodes('//testcase[failure or error]').Count
  $skipped = $xml.SelectNodes('//testcase[skipped and not(failure or error)]').Count
  $text = if ($failed) { "$failed of $total tests failed" } else { "$($total - $skipped) of $total tests passed" }
  if ($skipped) { $text += ", $skipped skipped" }
  @{ Total = $total; Failed = $failed; Text = $text }
}

function Get-RecordedResults {
  $statuses = (Invoke-GitHub GET "commits/$sha/status?per_page=100").statuses
  @($statuses | Where-Object { $_.context -like "$contextPrefix*" } | Sort-Object context)
}

function Get-ResultText($Results) {
  $commit = "commit $($sha.Substring(0, 7))"
  if (-not $Results) {
    return "**Unit tests:** no result for $commit yet. It is added here if the tests finish later."
  }
  $lines = foreach ($result in $Results) {
    # A run with fail-on-error off has the state success even when tests failed.
    $ok = $result.state -eq 'success' -and $result.description -notmatch '^\d+ of \d+ tests failed'
    $icon = if ($ok) { ':white_check_mark:' } else { ':x:' }
    $name = if (@($Results).Count -gt 1) { ' `' + ($result.context -replace "^$contextPrefix \((.*)\)$", '$1') + '`' } else { '' }
    "**Unit tests$($name):** $icon [$($result.description)]($($result.target_url)) for $commit"
  }
  $lines -join "`n`n"
}

function Update-Release([string] $Id) {
  # The other workflow may save a result while this one writes, so look again after writing.
  $written = $null
  foreach ($attempt in 1..3) {
    $text = Get-ResultText (Get-RecordedResults)
    if ($text -ceq $written) { return }
    $release = Invoke-GitHub GET "releases/$Id"
    $body = "$($release.body)"
    $block = "$startMark`n$text`n$endMark"
    $from = $body.IndexOf($startMark)
    $to = $body.IndexOf($endMark)
    if ($from -ge 0 -and $to -gt $from) {
      $newBody = $body.Substring(0, $from) + $block + $body.Substring($to + $endMark.Length)
    } elseif ($body.Trim()) {
      $newBody = $body.TrimEnd() + "`n`n" + $block
    } else {
      $newBody = $block
    }
    if ($newBody -cne $body) {
      Invoke-GitHub PATCH "releases/$Id" @{ body = $newBody } | Out-Null
      Write-Host "Release $($release.tag_name): $text"
    }
    $written = $text
  }
}

function Find-ReleaseIds {
  $tags = @()
  foreach ($page in 1..20) {
    # Assigned first: Windows PowerShell passes a JSON array down the pipeline as one object.
    $batch = Invoke-GitHub GET "tags?per_page=100&page=$page"
    $batch = @($batch | ForEach-Object { $_ })
    $tags += @($batch | Where-Object { $_.commit.sha -eq $sha } | ForEach-Object { $_.name })
    if ($batch.Count -lt 100) { break }
  }
  if (-not $tags) { return }
  $releases = Invoke-GitHub GET 'releases?per_page=100'
  $releases | ForEach-Object { $_ } | Where-Object { $tags -ccontains $_.tag_name } | ForEach-Object { $_.id }
}

try {
  if ($Record) {
    $result = $null
    try { $result = Get-TestResult $ReportPath } catch { Write-Warning "Cannot read ${ReportPath}: $_" }

    # A pull request is tested as a temporary merge commit, which no release is ever made from.
    if ($env:GITHUB_EVENT_NAME -like 'pull_request*') { exit 0 }

    if (-not $result) {
      $state = 'error'; $text = 'The tests did not finish'
    } elseif ($result.Total -eq 0) {
      $state = 'error'; $text = 'No tests were found'
    } else {
      # With fail-on-error off the caller has asked for failing tests not to mark the commit as failed.
      $state = if ($result.Failed -and $FailOnError -eq 'true') { 'failure' } else { 'success' }
      $text = $result.Text
    }
    Write-Host "Unit test result: $text"
    $context = if ($Project) { "$contextPrefix ($($Project -replace '\\', '/'))" } else { $contextPrefix }
    Invoke-GitHub POST "statuses/$sha" @{
      state       = $state
      context     = $context
      description = $text
      target_url  = "$env:GITHUB_SERVER_URL/$env:GITHUB_REPOSITORY/actions/runs/$env:GITHUB_RUN_ID"
    } | Out-Null
    foreach ($id in @(Find-ReleaseIds)) { Update-Release $id }
  } else {
    Update-Release $ReleaseId
  }
} catch {
  Write-Warning "The unit test result is not shown on the release: $_"
}
exit 0
