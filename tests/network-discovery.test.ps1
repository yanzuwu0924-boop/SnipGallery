# Runs with PowerShell 7 on Linux or Windows, using mock Windows cmdlets.
# Does not change the host firewall and does not certify real Windows behavior.
$ErrorActionPreference = 'Stop'
$global:SnipGalleryTestFirewallQueries = 0
$global:SnipGalleryTestProtocol = 'TCP'
$global:SnipGalleryTestProgram = 'test-runtime.exe'
$global:SnipGalleryEnabledProfiles = 3
$global:SnipGalleryQueryError = $false
function Get-NetAdapter {
    param([switch]$IncludeHidden)
    [pscustomobject]@{ ifIndex=7; InterfaceGuid='test-guid'; Name='Wi-Fi';
        InterfaceDescription='Wireless Adapter'; Status='Up'; HardwareInterface=$true }
}
function Get-NetIPAddress {
    param($AddressFamily)
    [pscustomobject]@{ InterfaceIndex=7; IPAddress='10.42.17.8'; PrefixLength=24; AddressState='Preferred' }
}
function Get-NetConnectionProfile {
    [CmdletBinding()]param()
    [pscustomobject]@{ InterfaceIndex=7; NetworkCategory='Private' }
}
function Get-NetIPInterface {
    param($AddressFamily)
    [pscustomobject]@{ InterfaceIndex=7; InterfaceMetric=20 }
}
function Get-NetRoute {
    [CmdletBinding()]param($AddressFamily, $DestinationPrefix)
    [pscustomobject]@{ InterfaceIndex=7 }
}
function Get-NetFirewallProfile {
    param($PolicyStore)
    $global:SnipGalleryTestFirewallQueries++
    1..3 | ForEach-Object { [pscustomobject]@{Enabled=($_ -le $global:SnipGalleryEnabledProfiles)} }
}
function Get-NetFirewallRule {
    param($PolicyStore,$Name)
    if ($global:SnipGalleryQueryError) { throw 'Access denied' }
    if ($Name -eq 'SnipGallery-Private-8765') {
        [pscustomobject]@{ Name=$Name; Enabled='True'; Direction='Inbound'; Action='Allow'; Profile=2; EdgeTraversalPolicy='Block' }
    } else {
        [pscustomobject]@{ Name=$Name; Enabled='True'; Direction='Inbound'; Action='Block'; Profile=5 }
    }
}
function Get-NetFirewallPortFilter {
    process { [pscustomobject]@{ LocalPort=@('8765'); Protocol=$global:SnipGalleryTestProtocol } }
}
function Get-NetFirewallAddressFilter {
    process {
        $address = if ($_.Name -eq 'SnipGallery-Private-8765') { 'LocalSubnet' } else { 'Any' }
        [pscustomobject]@{ RemoteAddress=@($address) }
    }
}
function Get-NetFirewallApplicationFilter {
    process { [pscustomobject]@{ Program=$global:SnipGalleryTestProgram } }
}
$path = Join-Path $PSScriptRoot '../scripts/network.ps1'
$normal = & $path -Program $global:SnipGalleryTestProgram | ConvertFrom-Json
if ($global:SnipGalleryTestFirewallQueries -ne 0 -or $null -ne $normal.firewall_ok) { throw 'Periodic discovery queried firewall' }
if ($normal.adapters.Count -ne 1 -or $normal.adapters[0].ip -ne '10.42.17.8') { throw 'Adapter discovery failed' }
Write-Output 'PASS: periodic address discovery makes no firewall queries'
foreach ($protocol in @('TCP','6')) {
    $global:SnipGalleryTestProtocol = $protocol
    $checked = & $path -Program $global:SnipGalleryTestProgram -CheckFirewall | ConvertFrom-Json
    if (!$checked.firewall_ok -or $checked.firewall_needs_setup) { throw "Valid TCP rule was not recognized: $protocol" }
    Write-Output "PASS: explicit firewall diagnostic accepts TCP representation $protocol"
}
$global:SnipGalleryTestProtocol = 'UDP'
$wrong = & $path -Program $global:SnipGalleryTestProgram -CheckFirewall | ConvertFrom-Json
if ($wrong.firewall_ok -or !$wrong.firewall_needs_setup) { throw 'UDP incorrectly reported as TCP' }
Write-Output 'PASS: explicit firewall diagnostic does not report UDP as configured'
$global:SnipGalleryTestProtocol = 'TCP'
$moved = & $path -Program 'new-runtime.exe' -CheckFirewall | ConvertFrom-Json
if (!$moved.firewall_needs_setup) { throw 'Changed program path should trigger setup' }
$global:SnipGalleryEnabledProfiles = 0
$off = & $path -Program 'new-runtime.exe' -CheckFirewall | ConvertFrom-Json
if ($off.firewall_ok -or $off.firewall_needs_setup -or $off.firewall_all_enabled -ne $false) { throw 'Disabled firewall triggered setup or lost warning' }
$global:SnipGalleryEnabledProfiles = 2
$partial = & $path -Program $global:SnipGalleryTestProgram -CheckFirewall | ConvertFrom-Json
if ($partial.firewall_ok -or $partial.firewall_needs_setup) { throw 'Partial protection triggered redundant setup' }
$global:SnipGalleryEnabledProfiles = 3
$global:SnipGalleryQueryError = $true
$failed = & $path -Program $global:SnipGalleryTestProgram -CheckFirewall | ConvertFrom-Json
if ($failed.firewall_ok -or $failed.firewall_needs_setup) { throw 'Query error triggered setup' }
Write-Output '8 scenarios passed (mock cmdlets; not a real Windows firewall test).'
