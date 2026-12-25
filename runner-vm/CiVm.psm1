# Host side of the customer CI machines. Windows PowerShell 5.1 on a Hyper-V host.
#
# Each machine boots from a chain of disks:
#   base     Windows as it comes from the ISO, never started. Shared and read-only.
#   layer    base + everything in the customer's runner.yml. Read-only once built.
#   work     what the machine writes while running jobs. Thrown away at each reset.
# The Hyper-V machine itself stays, so Windows keeps seeing the same hardware.

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# Windows PowerShell downloads many times slower with its progress bar.
$ProgressPreference = 'SilentlyContinue'

$script:SwitchName = 'ci-nat'
$script:GuestUser = 'ci'
$script:DormantLabel = 'ci-not-ready'
$script:GitHubApi = 'https://api.github.com'

# ---------------------------------------------------------------- folders ----

function Set-CiRoot([string]$Path) { $script:Root = $Path }

function Get-CiPath([string]$Child) { Join-Path $script:Root $Child }

function Write-Step([string]$Text) { Write-Host "$(Get-Date -Format HH:mm:ss)  $Text" }

function Assert-Administrator {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this in PowerShell as administrator.'
    }
}

function Get-HostSetting {
    $settings = @{ subnet = '172.30.77'; dns = @('1.1.1.1', '9.9.9.9') }
    $file = Get-CiPath 'host.json'
    if (Test-Path $file) {
        $json = Get-Content $file -Raw | ConvertFrom-Json
        foreach ($p in $json.PSObject.Properties) {
            if (-not $settings.ContainsKey($p.Name)) { throw "host.json: unknown setting '$($p.Name)'." }
            $settings[$p.Name] = $p.Value
        }
    }
    $settings
}

# ---------------------------------------------------------------- secrets ----
# Encrypted for this computer, in a folder only administrators can read, so the
# nightly task (which runs as SYSTEM) can use them.

function Set-CiSecret([string]$Name, [securestring]$Value) {
    Add-Type -AssemblyName System.Security
    $plain = [Net.NetworkCredential]::new('', $Value).Password
    if (-not $plain) { throw 'Nothing was entered.' }
    $bytes = [Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($plain), $null, 'LocalMachine')
    [IO.File]::WriteAllBytes((Get-CiPath "secrets\$Name.bin"), $bytes)
}

function Get-CiSecret([string]$Name) {
    Add-Type -AssemblyName System.Security
    $file = Get-CiPath "secrets\$Name.bin"
    if (-not (Test-Path $file)) { return $null }
    $bytes = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($file), $null, 'LocalMachine')
    [Text.Encoding]::UTF8.GetString($bytes)
}

function New-Password {
    $bytes = [byte[]]::new(24)
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    # The suffix satisfies Windows' complexity rule whatever the random part is.
    [Convert]::ToBase64String($bytes).Replace('+', 'x').Replace('/', 'y') + 'aA1!'
}

function Get-GuestCredential([string]$Customer) {
    $password = Get-CiSecret "guest-$Customer"
    if (-not $password) { throw "No stored password for $Customer. Run rebuild." }
    [pscredential]::new($script:GuestUser, (ConvertTo-SecureString $password -AsPlainText -Force))
}

# ------------------------------------------------------------- runner.yml ----

function Assert-Key($Map, [string[]]$Allowed, [string]$Where) {
    if ($Map -isnot [Collections.IDictionary]) { throw "runner.yml: $Where must be a set of 'name: value' lines." }
    foreach ($key in $Map.Keys) {
        if ($Allowed -notcontains $key) { throw "runner.yml: unknown setting '$key' in $Where. Known: $($Allowed -join ', ')." }
    }
}

function Get-Key($Map, [string]$Key, $Default) {
    if ($Map.Contains($Key) -and $null -ne $Map[$Key]) { $Map[$Key] } else { $Default }
}

function ConvertTo-RunnerConfig {
    # Checks a parsed runner.yml and fills in the defaults.
    param([Parameter(Mandatory)][Collections.IDictionary]$Yaml)

    Assert-Key $Yaml @('customer', 'repos', 'allowPublicRepos', 'labels', 'vm', 'labview', 'ni', 'env') 'the file'
    $customer = [string](Get-Key $Yaml 'customer' '')
    # Also the Windows computer name (with 'ci-' in front), which is limited to 15 characters.
    if ($customer -cnotmatch '^[a-z0-9]([a-z0-9-]{0,10}[a-z0-9])?$') {
        throw "runner.yml: customer must be 1 to 12 lower-case letters, digits or dashes, not '$customer'."
    }

    $repos = @(Get-Key $Yaml 'repos' @() | ForEach-Object { [string]$_ })
    foreach ($repo in $repos) {
        if ($repo -notmatch '^[\w.-]+/[\w.-]+$') { throw "runner.yml: '$repo' in repos must look like owner/name." }
    }
    if (@($repos | Sort-Object -Unique).Count -ne $repos.Count) { throw 'runner.yml: a repo is listed twice.' }

    $labels = @(Get-Key $Yaml 'labels' @("ci-$customer") | ForEach-Object { [string]$_ })
    foreach ($label in $labels) {
        if ($label -notmatch '^[\w.-]+$') { throw "runner.yml: label '$label' may only have letters, digits, '.', '_' and '-'." }
        if ($label -eq 'lv2020') { throw "runner.yml: the label lv2020 belongs to the existing Astemes runner." }
    }

    $vm = Get-Key $Yaml 'vm' @{}
    Assert-Key $vm @('cpus', 'memoryGB') 'vm'

    $labview = @(foreach ($lv in @(Get-Key $Yaml 'labview' @())) {
            Assert-Key $lv @('year', 'bitness', 'port') 'labview'
            $year = [int](Get-Key $lv 'year' 0)
            $bitness = [int](Get-Key $lv 'bitness' 64)
            if ($year -lt 2020) { throw 'runner.yml: labview needs a year, 2020 or later.' }
            if ($bitness -notin 32, 64) { throw 'runner.yml: labview bitness must be 32 or 64.' }
            [pscustomobject]@{ year = $year; bitness = $bitness; port = [int](Get-Key $lv 'port' 3363) }
        })
    if (@($labview | ForEach-Object { $_.port } | Sort-Object -Unique).Count -ne $labview.Count) {
        throw 'runner.yml: give each LabVIEW its own port.'
    }

    $ni = Get-Key $Yaml 'ni' @{}
    Assert-Key $ni @('acceptEulas', 'feeds', 'packages') 'ni'
    $packages = @(Get-Key $ni 'packages' @() | ForEach-Object { [string]$_ })
    if ($packages -and (Get-Key $ni 'acceptEulas' $false) -ne $true) {
        throw "runner.yml: read NI's licence agreements for these packages, then set ni.acceptEulas to true."
    }

    $envMap = Get-Key $Yaml 'env' @{}
    if ($envMap -isnot [Collections.IDictionary]) { throw "runner.yml: env must be a set of 'NAME: value' lines." }

    [pscustomobject]@{
        customer         = $customer
        vmName           = "ci-$customer"
        repos            = $repos
        allowPublicRepos = [bool](Get-Key $Yaml 'allowPublicRepos' $false)
        labels           = $labels
        cpus             = [int](Get-Key $vm 'cpus' 4)
        memoryGB         = [int](Get-Key $vm 'memoryGB' 8)
        labview          = $labview
        niFeeds          = @(Get-Key $ni 'feeds' @() | ForEach-Object { [string]$_ })
        niPackages       = $packages
        env              = @(foreach ($key in $envMap.Keys) { [pscustomobject]@{ name = [string]$key; value = [string]$envMap[$key] } })
    }
}

function Read-RunnerConfig([string]$Path) {
    $file = Join-Path $Path 'runner.yml'
    if (-not (Test-Path $file)) { throw "There is no runner.yml in $Path." }
    Import-Module powershell-yaml -ErrorAction Stop
    ConvertTo-RunnerConfig (Get-Content $file -Raw | ConvertFrom-Yaml)
}

# ------------------------------------------------------------------ state ----

function Get-CiState([string]$Customer) {
    $file = Get-CiPath "vms\$Customer\state.json"
    if (Test-Path $file) { Get-Content $file -Raw | ConvertFrom-Json }
}

function Save-CiState($State) {
    # Written beside the old file first, so an interrupted write never loses it.
    $file = Get-CiPath "vms\$($State.customer)\state.json"
    $State | ConvertTo-Json -Depth 5 | Set-Content "$file.new" -Encoding UTF8
    Move-Item "$file.new" $file -Force
}

function Get-AllCiState {
    Get-ChildItem (Get-CiPath 'vms') -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Get-CiState $_.Name }
}

function Assert-RepoOwnership($Config) {
    # A repo on two machines would let one customer's jobs run on another's.
    foreach ($other in @(Get-AllCiState | Where-Object { $_.customer -ne $Config.customer })) {
        foreach ($repo in $Config.repos) {
            if ($other.repos -contains $repo) { throw "$repo already belongs to the machine of $($other.customer)." }
        }
    }
}

function Select-GuestAddress([string]$Subnet, [string]$Customer) {
    $own = Get-CiState $Customer
    if ($own) { return $own.address }
    $used = @(Get-AllCiState | ForEach-Object { $_.address })
    foreach ($n in 10..250) { if ($used -notcontains "$Subnet.$n") { return "$Subnet.$n" } }
    throw "No free address in $Subnet.0/24."
}

# ----------------------------------------------------------------- GitHub ----

function Invoke-GitHub([string]$Method, [string]$Path, $Body) {
    $token = Get-CiSecret 'github-token'
    if (-not $token) { throw 'No GitHub token is stored. Run: ci-vm.ps1 token' }
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $request = @{
        Method  = $Method
        Uri     = "$script:GitHubApi/$Path"
        Headers = @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json'; 'User-Agent' = 'ci-vm' }
    }
    if ($Body) {
        $request.Body = ConvertTo-Json $Body -Depth 5
        $request.ContentType = 'application/json'
    }
    try { Invoke-RestMethod @request } catch { throw "GitHub refused $Method ${Path}: $($_.Exception.Message)" }
}

function Assert-RepoAccess($Config) {
    foreach ($repo in $Config.repos) {
        $info = Invoke-GitHub GET "repos/$repo"
        if (-not $info.private -and -not $Config.allowPublicRepos) {
            throw "$repo is public, so a pull request from a stranger could run code on this machine. Set allowPublicRepos in runner.yml only if outside pull requests need approval."
        }
    }
}

function Get-RepoRunner([string]$Repo, [string]$VmName) {
    $page = 1
    do {
        $found = @((Invoke-GitHub GET "repos/$Repo/actions/runners?per_page=100&page=$page").runners)
        $found | Where-Object { $_.name -match "^$([regex]::Escape($VmName))-\d{14}$" }
        $page++
    } while ($found.Count -eq 100)
}

function Enable-NewRunner($Config, [string]$Stamp) {
    # The new runners were registered with a label no workflow asks for. Giving
    # them the real labels is the moment the new machine takes over.
    foreach ($repo in $Config.repos) {
        $new = Get-RepoRunner $repo $Config.vmName | Where-Object { $_.name -eq "$($Config.vmName)-$Stamp" }
        if (-not $new) { throw "The new runner is not listed in $repo." }
        [void](Invoke-GitHub PUT "repos/$repo/actions/runners/$($new.id)/labels" @{ labels = $Config.labels })
    }
}

function Remove-RepoRunner([string[]]$Repos, [string]$VmName, [string]$OnlyStamp, [string]$ExceptStamp) {
    foreach ($repo in $Repos) {
        try {
            foreach ($runner in @(Get-RepoRunner $repo $VmName)) {
                if ($OnlyStamp -and $runner.name -ne "$VmName-$OnlyStamp") { continue }
                if ($ExceptStamp -and $runner.name -eq "$VmName-$ExceptStamp") { continue }
                [void](Invoke-GitHub DELETE "repos/$repo/actions/runners/$($runner.id)")
            }
        } catch {
            Write-Warning "Could not remove old runners from ${repo}: $($_.Exception.Message)"
        }
    }
}

# ------------------------------------------------------------------ disks ----

function Add-VolumeLetter($Partition) {
    if (-not [int]$Partition.DriveLetter) {
        $Partition | Add-PartitionAccessPath -AssignDriveLetter
        $Partition = $Partition | Get-Partition
    }
    "$($Partition.DriveLetter):"
}

function New-CiBase([string]$Iso, [string]$Edition, [int]$DiskGB) {
    $Iso = (Resolve-Path $Iso).ProviderPath
    $file = Get-CiPath "base\base-$(Get-Date -Format yyyyMMddHHmmss).vhdx"
    $done = $false
    $image = Mount-DiskImage $Iso -PassThru
    try {
        $source = "$(($image | Get-Volume).DriveLetter):\sources"
        $wim = Get-ChildItem $source -File | Where-Object { $_.Name -in 'install.wim', 'install.esd' } | Select-Object -First 1
        if (-not $wim) { throw "$Iso has no sources\install.wim." }
        $editions = @(Get-WindowsImage -ImagePath $wim.FullName)
        if (-not $Edition -and $editions.Count -eq 1) { $Edition = $editions[0].ImageName }
        $index = ($editions | Where-Object { $_.ImageName -eq $Edition }).ImageIndex
        if (-not $index) { throw "Choose -Edition from: $($editions.ImageName -join '; ')" }

        Write-Step "Writing $Edition to $file"
        [void](New-VHD -Path $file -Dynamic -SizeBytes ($DiskGB * 1GB))
        $disk = Mount-VHD $file -Passthru | Get-Disk
        $disk | Initialize-Disk -PartitionStyle GPT
        $disk | Get-Partition | Remove-Partition -Confirm:$false
        $boot = $disk | New-Partition -Size 260MB -GptType '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
        [void]($boot | Format-Volume -FileSystem FAT32 -Confirm:$false)
        [void]($disk | New-Partition -Size 16MB -GptType '{e3c9e316-0b5c-4db8-817d-f92df00215ae}')
        $windows = $disk | New-Partition -UseMaximumSize
        [void]($windows | Format-Volume -FileSystem NTFS -NewFileSystemLabel Windows -Confirm:$false)
        $bootDrive = Add-VolumeLetter $boot
        $windowsDrive = Add-VolumeLetter $windows
        [void](Expand-WindowsImage -ImagePath $wim.FullName -Index $index -ApplyPath "$windowsDrive\")
        & bcdboot.exe "$windowsDrive\Windows" /s $bootDrive /f UEFI | Out-Host
        if ($LASTEXITCODE) { throw "bcdboot failed with exit code $LASTEXITCODE." }
        $done = $true
    } finally {
        Dismount-VHD $file -ErrorAction SilentlyContinue
        [void](Dismount-DiskImage $Iso)
        if (-not $done) { Remove-Item $file -Force -ErrorAction SilentlyContinue }
    }
    Set-ItemProperty $file IsReadOnly $true
    @{ disk = $file; edition = $Edition } | ConvertTo-Json | Set-Content (Get-CiPath 'base\current.json') -Encoding UTF8
    Write-Step 'Base disk ready. The next rebuild of each machine uses it.'
}

function Get-CiBase {
    $file = Get-CiPath 'base\current.json'
    if (-not (Test-Path $file)) { throw 'There is no base disk yet. Run: ci-vm.ps1 base -Iso <file>' }
    (Get-Content $file -Raw | ConvertFrom-Json).disk
}

function New-ChildDisk([string]$Parent, [string]$Path) {
    [void](New-VHD -Path $Path -ParentPath $Parent -Differencing)
}

function Remove-CiDisk([string[]]$Path) {
    foreach ($file in $Path) {
        if ($file -and (Test-Path $file)) { Remove-Item $file -Force }
    }
}

function Remove-UnusedBase {
    $used = @(Get-CiBase) + @(Get-AllCiState | ForEach-Object { $_.base })
    Get-ChildItem (Get-CiPath 'base') -Filter 'base-*.vhdx' |
        Where-Object { $used -notcontains $_.FullName } |
        ForEach-Object { Remove-Item $_.FullName -Force }
}

function New-UnattendXml {
    # Answers for Windows' first start, so nobody has to click through it.
    param([string]$ComputerName, [string]$User, [string]$Password, [string]$ProductKey, [string]$TimeZone)
    $e = { param($s) [Security.SecurityElement]::Escape($s) }
    $key = if ($ProductKey) { "<ProductKey>$(& $e $ProductKey)</ProductKey>" } else { '' }
    $component = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
    @"
<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="specialize">
    <component name="Microsoft-Windows-Shell-Setup" $component>
      <ComputerName>$(& $e $ComputerName)</ComputerName>$key
      <TimeZone>$(& $e $TimeZone)</TimeZone>
    </component>
    <component name="Microsoft-Windows-SecureStartup-FilterDriver" $component>
      <PreventDeviceEncryption>true</PreventDeviceEncryption>
    </component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" $component>
      <InputLocale>en-US</InputLocale>
      <SystemLocale>en-US</SystemLocale>
      <UILanguage>en-US</UILanguage>
      <UserLocale>en-US</UserLocale>
    </component>
    <component name="Microsoft-Windows-Shell-Setup" $component>
      <OOBE>
        <HideEULAPage>true</HideEULAPage>
        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>
        <HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
        <ProtectYourPC>3</ProtectYourPC>
      </OOBE>
      <UserAccounts>
        <LocalAccounts>
          <LocalAccount wcm:action="add" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
            <Name>$(& $e $User)</Name>
            <Group>Administrators</Group>
            <Password><Value>$(& $e $Password)</Value><PlainText>true</PlainText></Password>
          </LocalAccount>
        </LocalAccounts>
      </UserAccounts>
    </component>
  </settings>
</unattend>
"@
}

function Get-CiTool {
    # Downloads the pinned installers once and checks their hash every time.
    $tools = Get-Content (Join-Path $PSScriptRoot 'tools.json') -Raw | ConvertFrom-Json
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    foreach ($tool in $tools.PSObject.Properties) {
        $file = Get-CiPath "downloads\$($tool.Name)-$($tool.Value.version)$([IO.Path]::GetExtension($tool.Value.url))"
        if (-not (Test-Path $file)) {
            Write-Step "Downloading $($tool.Name) $($tool.Value.version)"
            Invoke-WebRequest $tool.Value.url -OutFile "$file.part" -UseBasicParsing
            Move-Item "$file.part" $file
        }
        if ((Get-FileHash $file -Algorithm SHA256).Hash -ne $tool.Value.sha256) {
            Remove-Item $file -Force
            throw "$file did not match its SHA-256 in tools.json, so it was deleted."
        }
        [pscustomobject]@{ name = $tool.Name; file = $file }
    }
}

function Add-GuestFile {
    # Puts everything the machine needs for its first start on its disk.
    param([string]$Disk, $Config, [string]$Path, [string]$Unattend, [object[]]$Tools)
    $partition = Mount-VHD $Disk -Passthru | Get-Disk | Get-Partition | Sort-Object Size | Select-Object -Last 1
    try {
        $drive = Add-VolumeLetter $partition
        [void](New-Item -ItemType Directory -Force "$drive\Windows\Panther", "$drive\ci\payload", "$drive\ci\repo")
        [IO.File]::WriteAllText("$drive\Windows\Panther\unattend.xml", $Unattend)
        Copy-Item (Join-Path $PSScriptRoot 'guest') "$drive\ci\guest" -Recurse
        Get-ChildItem $Path -Force | Where-Object { $_.Name -ne '.git' } | Copy-Item -Destination "$drive\ci\repo" -Recurse -Force
        $Config | ConvertTo-Json -Depth 5 | Set-Content "$drive\ci\config.json" -Encoding UTF8
        foreach ($tool in $Tools) {
            Copy-Item $tool.file "$drive\ci\payload\$($tool.name)$([IO.Path]::GetExtension($tool.file))"
        }
    } finally {
        Dismount-VHD $Disk
    }
}

# ---------------------------------------------------------------- machine ----

function Initialize-CiHost {
    if (-not (Get-Service vmms -ErrorAction SilentlyContinue)) {
        throw 'Hyper-V is not installed on this computer. See "First trial" in README.md.'
    }
    if (-not (Get-Command New-VM -ErrorAction SilentlyContinue)) {
        # A separate Windows feature, which can be off while Hyper-V itself is on.
        $fix = if (Get-Command Install-WindowsFeature -ErrorAction SilentlyContinue) {
            'Install-WindowsFeature Hyper-V-PowerShell'
        } else {
            'Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-Management-PowerShell'
        }
        throw "Hyper-V is on, but its PowerShell module is not. Run this, then open a new PowerShell window: $fix"
    }
    foreach ($folder in 'base', 'downloads', 'secrets', 'vms', 'logs') {
        [void](New-Item -ItemType Directory -Force (Get-CiPath $folder))
    }
    # Administrators (S-1-5-32-544) and SYSTEM (S-1-5-18) only.
    & icacls.exe (Get-CiPath 'secrets') /inheritance:r /grant '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE) { throw 'Could not protect the secrets folder.' }

    if (-not (Get-Module powershell-yaml -ListAvailable)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        if (-not (Get-PackageProvider NuGet -ListAvailable -ErrorAction SilentlyContinue)) {
            [void](Install-PackageProvider NuGet -MinimumVersion 2.8.5.201 -Force)
        }
        Install-Module powershell-yaml -RequiredVersion 0.4.12 -Scope AllUsers -Force
    }

    $subnet = (Get-HostSetting).subnet
    if (-not (Get-VMSwitch $script:SwitchName -ErrorAction SilentlyContinue)) {
        [void](New-VMSwitch $script:SwitchName -SwitchType Internal)
    }
    if (-not (Get-NetIPAddress -IPAddress "$subnet.1" -ErrorAction SilentlyContinue)) {
        [void](New-NetIPAddress -IPAddress "$subnet.1" -PrefixLength 24 -InterfaceAlias "vEthernet ($script:SwitchName)")
    }
    if (-not (Get-NetNat $script:SwitchName -ErrorAction SilentlyContinue)) {
        [void](New-NetNat $script:SwitchName -InternalIPInterfaceAddressPrefix "$subnet.0/24")
    }
    Write-Step "Host ready. Files are in $script:Root."
}

function New-CiMachine($Config) {
    $name = $Config.vmName
    [void](New-VM -Name $name -Generation 2 -MemoryStartupBytes ($Config.memoryGB * 1GB) -NoVHD `
            -SwitchName $script:SwitchName -Path (Get-CiPath "vms\$($Config.customer)"))
    Set-VM $name -AutomaticCheckpointsEnabled $false -CheckpointType Disabled `
        -AutomaticStartAction StartIfRunning -AutomaticStopAction ShutDown
    # Windows 11 needs a TPM.
    Set-VMKeyProtector $name -NewLocalKeyProtector
    Enable-VMTPM $name
    # Fixed, so activation sees the same network card every time. 0A marks an
    # address that no manufacturer hands out, the rest comes from the name.
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($name))
    Set-VMNetworkAdapter -VMName $name -StaticMacAddress ('0A155D{0:X2}{1:X2}{2:X2}' -f $hash[0], $hash[1], $hash[2])
    Add-NetworkRule $name
}

function Add-NetworkRule([string]$VmName) {
    # Internet only: no other customer's machine, no local network, not this host.
    # Extended rules, because the plain ones also block finding the gateway (ARP).
    $weight = 100
    foreach ($range in '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10', '::/0') {
        foreach ($direction in 'Inbound', 'Outbound') {
            Add-VMNetworkAdapterExtendedAcl -VMName $VmName -Action Deny -Direction $direction -RemoteIPAddress $range -Weight $weight
            $weight++
        }
    }
}

function Set-MachineDisk([string]$VmName, [string]$Disk) {
    Get-VMHardDiskDrive $VmName | Remove-VMHardDiskDrive
    Add-VMHardDiskDrive $VmName -Path $Disk
    Set-VMFirmware $VmName -FirstBootDevice (Get-VMHardDiskDrive $VmName)
}

function Stop-Machine([string]$VmName) {
    if ((Get-VM $VmName).State -eq 'Off') { return }
    try { Stop-VM $VmName -Force } catch { Write-Warning "Switching $VmName off: $($_.Exception.Message)" }
    if ((Get-VM $VmName).State -ne 'Off') { Stop-VM $VmName -TurnOff -Force }
}

function Wait-Guest([string]$VmName, [pscredential]$Credential, [int]$Minutes = 30) {
    # Ready means that Windows accepts the password and has finished its first start.
    $until = (Get-Date).AddMinutes($Minutes)
    $last = 'no answer yet'
    while ((Get-Date) -lt $until) {
        try {
            $ready = Invoke-Command -VMName $VmName -Credential $Credential -ErrorAction Stop -ScriptBlock {
                $setup = Get-ItemProperty HKLM:\SYSTEM\Setup
                -not ($setup.SystemSetupInProgress -or $setup.OOBEInProgress)
            }
            if ($ready) { return }
            $last = 'Windows is still setting itself up'
        } catch { $last = $_.Exception.Message }
        Start-Sleep -Seconds 5
    }
    throw "$VmName was not ready after $Minutes minutes: $last"
}

function Invoke-Guest([string]$VmName, [pscredential]$Credential, [string]$Script, [hashtable]$Parameters = @{}) {
    # Runs a script from C:\ci\guest in the machine and returns its output.
    Invoke-Command -VMName $VmName -Credential $Credential -ArgumentList $Script, $Parameters -ScriptBlock {
        param($Script, $Parameters)
        Set-ExecutionPolicy Bypass -Scope Process -Force
        $ProgressPreference = 'SilentlyContinue'
        & "C:\ci\guest\$Script" @Parameters
    }
}

function Restart-Guest([string]$VmName, [pscredential]$Credential) {
    Stop-Machine $VmName
    Start-VM $VmName
    Wait-Guest $VmName $Credential
}

function Stop-GuestRunner([string]$VmName, [pscredential]$Credential, [int]$WaitMinutes) {
    # Waits for the running job, then stops the runners so no new one starts.
    # A job that arrives in the instant between the two is cancelled and can be run again.
    $until = (Get-Date).AddMinutes($WaitMinutes)
    while (-not (Invoke-Guest $VmName $Credential 'stop-runners.ps1')) {
        if ((Get-Date) -gt $until) { throw "$VmName is still running a job after $WaitMinutes minutes. Nothing was changed." }
        Start-Sleep -Seconds 15
    }
}

function Enter-MachineLock([string]$Customer) {
    # Keeps the nightly reset away from a rebuild that is still going on.
    try {
        [IO.File]::Open((Get-CiPath "vms\$Customer\lock"), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw "Another reset or rebuild of $Customer is running."
    }
}

# --------------------------------------------------------------- commands ----

function Invoke-CiRebuild([string]$Path, [int]$WaitMinutes, [switch]$KeepFailed) {
    $Path = (Resolve-Path $Path).ProviderPath
    $config = Read-RunnerConfig $Path
    $name = $config.vmName
    $folder = Get-CiPath "vms\$($config.customer)"
    $base = Get-CiBase
    Assert-RepoOwnership $config
    Assert-RepoAccess $config
    $tools = @(Get-CiTool)

    [void](New-Item -ItemType Directory -Force $folder)
    $lock = Enter-MachineLock $config.customer
    try {
        $old = Get-CiState $config.customer
        $stamp = Get-Date -Format yyyyMMddHHmmss
        $layer = Join-Path $folder "layer-$stamp.vhdx"
        $work = Join-Path $folder "work-$stamp.vhdx"
        $address = Select-GuestAddress (Get-HostSetting).subnet $config.customer

        if (-not (Get-CiSecret "guest-$($config.customer)")) {
            Set-CiSecret "guest-$($config.customer)" (ConvertTo-SecureString (New-Password) -AsPlainText -Force)
        }
        $credential = Get-GuestCredential $config.customer

        if (-not (Get-VM $name -ErrorAction SilentlyContinue)) {
            Write-Step "Creating $name"
            New-CiMachine $config
        } elseif ($old -and (Get-VM $name).State -eq 'Running' -and (Get-VMHardDiskDrive $name).Path -eq $old.work) {
            Write-Step "Waiting for $name to be free"
            Stop-GuestRunner $name $credential $WaitMinutes
        }
        try {
            Stop-Machine $name
            Set-VM $name -ProcessorCount $config.cpus -StaticMemory -MemoryStartupBytes ($config.memoryGB * 1GB)

            Write-Step 'Preparing the disk'
            New-ChildDisk $base $layer
            $unattend = New-UnattendXml -ComputerName $name -User $script:GuestUser `
                -Password $credential.GetNetworkCredential().Password `
                -ProductKey (Get-CiSecret "windows-key-$($config.customer)") -TimeZone (Get-TimeZone).Id
            Add-GuestFile -Disk $layer -Config $config -Path $Path -Unattend $unattend -Tools $tools
            Set-MachineDisk $name $layer

            Write-Step 'Starting Windows for the first time'
            Start-VM $name
            Wait-Guest $name $credential
            $network = @{ Address = $address; Gateway = "$((Get-HostSetting).subnet).1"; Dns = @((Get-HostSetting).dns) }
            Invoke-Guest $name $credential 'network.ps1' $network | Out-Host

            foreach ($step in 'windows', 'tools', 'ni', 'labview', 'packages', 'customer') {
                Write-Step "Setup: $step"
                # A step that needs a restart asks for it, and is run again afterwards.
                for ($i = 1; (Invoke-Guest $name $credential 'setup.ps1' @{ Step = $step }) -eq 'restart'; $i++) {
                    if ($i -gt 5) { throw "Setup step $step keeps asking for a restart." }
                    Write-Step 'Restarting Windows'
                    Restart-Guest $name $credential
                }
            }
            Restart-Guest $name $credential
            Write-Step 'Verifying'
            Invoke-Guest $name $credential 'verify.ps1' | Out-Host
            $inventory = @(Invoke-Guest $name $credential 'inventory.ps1')

            foreach ($repo in $config.repos) {
                Write-Step "Registering a runner for $repo"
                Invoke-Guest $name $credential 'register.ps1' @{
                    Repo = $repo; Name = "$name-$stamp"; Label = $script:DormantLabel; Credential = $credential
                    Token = (Invoke-GitHub POST "repos/$repo/actions/runners/registration-token").token
                } | Out-Host
            }
            Invoke-Guest $name $credential 'finish.ps1' | Out-Host

            Write-Step 'Switching to the new disk'
            Stop-Machine $name
            Set-ItemProperty $layer IsReadOnly $true
            New-ChildDisk $layer $work
            Set-MachineDisk $name $work
            Start-VM $name
            Wait-Guest $name $credential
            Enable-NewRunner $config $stamp
            Save-CiState ([pscustomobject]@{
                    customer = $config.customer; vmName = $name; address = $address; repos = $config.repos
                    base = $base; layer = $layer; work = $work; stamp = $stamp
                    built = (Get-Date -Format s); reset = $null
                })
        } catch {
            $failure = $_
            Write-Warning "Rebuild failed: $($failure.Exception.Message)"
            if ($config.repos) { Remove-RepoRunner $config.repos $name -OnlyStamp $stamp }
            if ($KeepFailed) {
                Write-Warning "$name still has the failed disk. Run rebuild again when you are done looking at it."
            } else {
                Stop-Machine $name
                Get-VMHardDiskDrive $name | Remove-VMHardDiskDrive
                Remove-CiDisk $work, $layer
                if ($old) {
                    Set-MachineDisk $name $old.work
                    Start-VM $name
                    Write-Warning "$name is back on its previous disk."
                }
            }
            throw $failure
        }
        # From here on the new machine is in use, so problems are only reported.
        if ($inventory) {
            [void](New-Item -ItemType Directory -Force (Join-Path $Path 'inventory'))
            [IO.File]::WriteAllLines((Join-Path $Path 'inventory\nipkg.txt'), [string[]]$inventory)  # UTF-8 without a marker
            Write-Step 'Wrote inventory\nipkg.txt. Commit it, so the weekly dependency check sees the NI software.'
        }
        if ($old) {
            Remove-RepoRunner @(@($old.repos) + $config.repos | Sort-Object -Unique) $name -ExceptStamp $stamp
        }
        Get-ChildItem $folder -Filter '*.vhdx' |
            Where-Object { $_.FullName -notin $layer, $work } |
            ForEach-Object { Remove-CiDisk $_.FullName }
        Remove-UnusedBase
        Write-Step "$name is ready."
    } finally {
        $lock.Dispose()
    }
}

function Invoke-CiReset([string]$Customer, [int]$WaitMinutes, [switch]$Force) {
    if ($Customer -eq 'all') {
        $failed = @(foreach ($state in @(Get-AllCiState)) {
                try { Invoke-CiReset $state.customer $WaitMinutes -Force:$Force }
                catch { Write-Warning "$($state.customer): $($_.Exception.Message)"; $state.customer }
            })
        if ($failed) { throw "Not reset: $($failed -join ', ')." }
        return
    }
    $state = Get-CiState $Customer
    if (-not $state) { throw "There is no machine for $Customer." }
    $name = $state.vmName
    $lock = Enter-MachineLock $Customer
    try {
        $credential = Get-GuestCredential $Customer
        if ((Get-VM $name).State -eq 'Running') {
            try {
                Wait-Guest $name $credential -Minutes 3
                Stop-GuestRunner $name $credential $WaitMinutes
            } catch {
                if (-not $Force) { throw }
                Write-Warning $_.Exception.Message
            }
        }
        Write-Step "Resetting $name"
        Stop-Machine $name
        $oldWork = $state.work
        $state.work = Join-Path (Get-CiPath "vms\$Customer") "work-$(Get-Date -Format yyyyMMddHHmmss).vhdx"
        New-ChildDisk $state.layer $state.work
        Set-MachineDisk $name $state.work
        $state.reset = Get-Date -Format s
        Save-CiState $state
        Remove-CiDisk $oldWork
        Start-VM $name
        Wait-Guest $name $credential
        Write-Step "$name is ready."
    } finally {
        $lock.Dispose()
    }
}

function Register-CiNightlyReset([string]$Script, [string]$At) {
    $log = Get-CiPath 'logs\nightly-reset.log'
    $command = "& '$Script' reset -Customer all -Root '$script:Root' *> '$log'; exit [int](-not `$?)"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded"
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew
    [void](Register-ScheduledTask 'Reset CI machines' -Action $action -Settings $settings -User 'SYSTEM' -RunLevel Highest `
            -Trigger (New-ScheduledTaskTrigger -Daily -At $At) -Force)
    Write-Step "Every machine is reset at $At. Log: $log"
}

function Get-CiStatus {
    foreach ($state in @(Get-AllCiState)) {
        $vm = Get-VM $state.vmName -ErrorAction SilentlyContinue
        $size = Get-ChildItem (Get-CiPath "vms\$($state.customer)") -Filter '*.vhdx' | Measure-Object Length -Sum
        [pscustomobject]@{
            Customer = $state.customer
            Machine  = $state.vmName
            State    = if ($vm) { $vm.State } else { 'missing' }
            Built    = $state.built
            Reset    = $state.reset
            DiskGB   = [Math]::Round($size.Sum / 1GB, 1)
            Repos    = $state.repos -join ', '
        }
    }
}

function Remove-CiMachine([string]$Customer) {
    $state = Get-CiState $Customer
    if (-not $state) { throw "There is no machine for $Customer." }
    if ((Read-Host "Delete $($state.vmName) with its disks and runners? Type the customer name to go on") -ne $Customer) {
        throw 'Nothing was deleted.'
    }
    if ($state.repos) { Remove-RepoRunner $state.repos $state.vmName }
    if (Get-VM $state.vmName -ErrorAction SilentlyContinue) {
        Stop-Machine $state.vmName
        Remove-VM $state.vmName -Force
    }
    Get-ChildItem (Get-CiPath "vms\$Customer") -Recurse -File | Set-ItemProperty -Name IsReadOnly -Value $false
    Remove-Item (Get-CiPath "vms\$Customer") -Recurse -Force
    Remove-Item (Get-CiPath "secrets\guest-$Customer.bin") -Force -ErrorAction SilentlyContinue
    Write-Step "$($state.vmName) is gone. Its Windows key, if you stored one, is kept."
}

Export-ModuleMember -Function Set-CiRoot, Assert-Administrator, Set-CiSecret, Initialize-CiHost, New-CiBase,
    Invoke-CiRebuild, Invoke-CiReset, Register-CiNightlyReset, Get-CiStatus, Remove-CiMachine
