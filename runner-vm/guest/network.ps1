# Gives the machine its fixed address. The host's network has no DHCP server.
param([string]$Address, [string]$Gateway, [string[]]$Dns)
$ErrorActionPreference = 'Stop'

$adapter = Get-NetAdapter -Physical | Select-Object -First 1
Set-NetIPInterface -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -Dhcp Disabled
Remove-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -Confirm:$false -ErrorAction SilentlyContinue
Remove-NetRoute -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -Confirm:$false -ErrorAction SilentlyContinue
[void](New-NetIPAddress -InterfaceIndex $adapter.ifIndex -IPAddress $Address -PrefixLength 24 -DefaultGateway $Gateway)
Set-DnsClientServerAddress -InterfaceIndex $adapter.ifIndex -ServerAddresses $Dns

$until = (Get-Date).AddMinutes(2)
while (-not (Resolve-DnsName github.com -Type A -QuickTimeout -ErrorAction SilentlyContinue)) {
    if ((Get-Date) -gt $until) { throw "The machine cannot look up github.com through $($Dns -join ', ')." }
    Start-Sleep -Seconds 3
}
