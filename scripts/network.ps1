param([Parameter(Mandatory=$true)][string]$Program, [switch]$CheckFirewall)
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
        guid = [string]$adapter.InterfaceGuid; alias = [string]$adapter.Name
        description = [string]$adapter.InterfaceDescription
        ip = [string]$addr.IPAddress; prefix = [int]$addr.PrefixLength
        status = [string]$adapter.Status; state = [string]$addr.AddressState
        physical = [bool]$adapter.HardwareInterface; gateway = [bool]($null -ne $route)
        metric = [int]$ipif.InterfaceMetric; profile = [string]$profile.NetworkCategory
    }
}
function Test-SnipGalleryRules {
    try {
        $allow = Get-NetFirewallRule -PolicyStore ActiveStore -Name 'SnipGallery-Private-8765'
        $block = Get-NetFirewallRule -PolicyStore ActiveStore -Name 'SnipGallery-Block-8765'
    } catch {
        if ($_.CategoryInfo.Category -eq 'ObjectNotFound') { return $false }
        throw
    }
    if (!$allow -or !$block) { return $false }
    $pa = $allow | Get-NetFirewallPortFilter
    $pb = $block | Get-NetFirewallPortFilter
    $aa = $allow | Get-NetFirewallAddressFilter
    $ab = $block | Get-NetFirewallAddressFilter
    $ap = $allow | Get-NetFirewallApplicationFilter
    $bp = $block | Get-NetFirewallApplicationFilter
    return $allow.Enabled -eq 'True' -and $block.Enabled -eq 'True' -and
        $allow.Direction -eq 'Inbound' -and $block.Direction -eq 'Inbound' -and
        $allow.Action -eq 'Allow' -and $block.Action -eq 'Block' -and
        [int]$allow.Profile -eq 2 -and [int]$block.Profile -eq 5 -and
        [string]$pa.LocalPort -eq '8765' -and [string]$pb.LocalPort -eq '8765' -and
        [string]$pa.Protocol -in @('TCP', '6') -and [string]$pb.Protocol -in @('TCP', '6') -and
        [string]$aa.RemoteAddress -eq 'LocalSubnet' -and [string]$ab.RemoteAddress -eq 'Any' -and
        [string]$ap.Program -eq $Program -and [string]$bp.Program -eq $Program -and
        [string]$allow.EdgeTraversalPolicy -eq 'Block'
}
$firewallOK = $null
$allEnabled = $null
$needsSetup = $false
if ($CheckFirewall) {
    $firewallOK = $false
    try {
        $fw = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
        if ($fw.Count -eq 3) {
            $enabledCount = @($fw | Where-Object { $_.Enabled -eq 'True' }).Count
            $allEnabled = $enabledCount -eq 3
            # Installing application rules cannot turn on a disabled firewall.
            if ($enabledCount -gt 0) {
                $rulesOK = Test-SnipGalleryRules
                $needsSetup = $rulesOK -eq $false
                $firewallOK = $allEnabled -and $rulesOK
            }
        }
    } catch {
        # An inconclusive query is not evidence that the rules need replacing.
        $needsSetup = $false
    }
}
[pscustomobject]@{
    adapters = @($rows)
    firewall_ok = $firewallOK
    firewall_all_enabled = $allEnabled
    firewall_needs_setup = $needsSetup
} | ConvertTo-Json -Depth 5 -Compress
