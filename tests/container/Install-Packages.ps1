. $PSScriptRoot\Common.ps1
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$ProgressPreference = 'SilentlyContinue'
$r = Invoke-RestMethod https://api.github.com/repos/Flydroid/lvpm/releases/latest
$r.tag_name; $r.assets | ForEach-Object { "$($_.name) $($_.digest)" }
$a = $r.assets | Where-Object name -like '*windows-x64.zip'
Invoke-WebRequest $a.browser_download_url -OutFile C:\lvpm.zip -UseBasicParsing
if ("sha256:$((Get-FileHash C:\lvpm.zip).Hash)" -ne $a.digest) { throw 'lvpm checksum mismatch' }
Expand-Archive C:\lvpm.zip C:\lvpm -Force
$exe = (Get-ChildItem C:\lvpm -Recurse -Filter lvpm.exe)[0].FullName
cmd /c "`"$exe`" --help 2>&1"
cmd /c "`"$exe`" install --help 2>&1"
$sw = [Diagnostics.Stopwatch]::StartNew()
cmd /c "`"$exe`" install astemes_lib_lunit astemes_lib_lunit_cli --yes 2>&1"
"TIMING lvpm install $([int]$sw.Elapsed.TotalSeconds) s, exit code $LASTEXITCODE"
Get-ChildItem "$LV\vi.lib\Astemes", 'C:\Program Files (x86)\National Instruments\Shared\LabVIEW CLI\Operations', 'C:\Program Files\NI\LVAddons' -ErrorAction SilentlyContinue | ForEach-Object FullName
exit 0
