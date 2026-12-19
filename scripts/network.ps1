$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$rows = @()
$adapters = @(Get-NetAdapter -IncludeHidden)
$addresses = @(Get-NetIPAddress -AddressFamily IPv4)
$profiles = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue)
$interfaces = @(Get-NetIPInterface -AddressFamily IPv4)
$routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)
foreach ($addr in $addresses) {
    $adapter = $adapters | Where-Object { $_.ifIndex -eq $addr.InterfaceIndex } | Select-Object -First 1
    if (!$adapter) { continue }
    $profile = $profiles | Where-Object { $_.InterfaceIndex -eq $addr.InterfaceIndex } | Select-Object -First 1
    $ipif = $interfaces | Where-Object { $_.InterfaceIndex -eq $addr.InterfaceIndex } | Select-Object -First 1
    $route = $routes | Where-Object { $_.InterfaceIndex -eq $addr.InterfaceIndex } | Select-Object -First 1
    $rows += [pscustomobject]@{
        alias = [string]$adapter.Name
        description = [string]$adapter.InterfaceDescription
        ip = [string]$addr.IPAddress; prefix = [int]$addr.PrefixLength
        status = [string]$adapter.Status; state = [string]$addr.AddressState
        physical = [bool]$adapter.HardwareInterface; gateway = [bool]($null -ne $route)
        metric = [int]$ipif.InterfaceMetric; profile = [string]$profile.NetworkCategory
    }
}
[pscustomobject]@{ adapters = @($rows) } | ConvertTo-Json -Depth 5 -Compress
