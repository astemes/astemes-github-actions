. $PSScriptRoot\Common.ps1
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$ProgressPreference = 'SilentlyContinue'
$r = Invoke-RestMethod https://api.github.com/repos/Flydroid/lvpm/releases/latest
$r.tag_name; $r.assets | ForEach-Object { "$($_.name) $($_.digest)" }
$a = $r.assets | Where-Object name -like 'lvpm-x86_64-pc-windows-msvc.zip'
Invoke-WebRequest $a.browser_download_url -OutFile C:\lvpm.zip -UseBasicParsing
if ("sha256:$((Get-FileHash C:\lvpm.zip).Hash)" -ne $a.digest) { throw 'lvpm checksum mismatch' }
Expand-Archive C:\lvpm.zip C:\lvpm -Force
$exe = (Get-ChildItem C:\lvpm -Recurse -Filter lvpm.exe)[0].FullName
cmd /c "`"$exe`" --help 2>&1"
cmd /c "`"$exe`" install --help 2>&1"
$sw = [Diagnostics.Stopwatch]::StartNew()
cmd /c "`"$exe`" install astemes_lib_lunit astemes_lib_lunit_cli 2>&1 <nul"
"TIMING lvpm install $([int]$sw.Elapsed.TotalSeconds) s, exit code $LASTEXITCODE"
$ops = 'C:\Program Files (x86)\National Instruments\Shared\LabVIEW CLI\Operations'
Get-ChildItem "$LV\vi.lib\Astemes", $ops, 'C:\Program Files\NI\LVAddons' -ErrorAction SilentlyContinue | ForEach-Object FullName
if (-not (Test-Path "$ops\LUnitCLI")) {
  'lvpm did not register LUnit; unpacking the packages instead'
  Invoke-WebRequest https://github.com/astemes/astemes-lunit/releases/download/v2.1.2/astemes_lib_lunit-2.1.2.6.vip -OutFile C:\lunit.zip -UseBasicParsing
  Copy-Item (Get-ChildItem C:\ws\lunit-cli\.github\linux-test\*.vip)[0].FullName C:\lunitcli.zip
  foreach ($n in 'lunit', 'lunitcli') {
    Expand-Archive "C:\$n.zip" "C:\$n" -Force
    Copy-Item "C:\$n\File Group 0\*" $LV -Recurse -Force
  }
  Copy-Item "$LV\vi.lib\Astemes\LUnit CLI\LUnitCLI" $ops -Recurse -Force
}
exit 0
