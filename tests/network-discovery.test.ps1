# Runs with PowerShell 7 on Linux or Windows, using mock Windows cmdlets.
# Does not change the host firewall and does not certify real Windows behavior.
$ErrorActionPreference = 'Stop'
$global:SnipGalleryTestFirewallQueries = 0
$global:SnipGalleryTestProtocol = 'TCP'
$global:SnipGalleryTestProgram = 'test-runtime.exe'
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
    1..3 | ForEach-Object { [pscustomobject]@{Enabled='True'} }
}
function Get-NetFirewallRule {
    param($PolicyStore,$Name)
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
    if (!$checked.firewall_ok) { throw "Valid TCP rule was not recognized: $protocol" }
    Write-Output "PASS: explicit firewall diagnostic accepts TCP representation $protocol"
}
$global:SnipGalleryTestProtocol = 'UDP'
$wrong = & $path -Program $global:SnipGalleryTestProgram -CheckFirewall | ConvertFrom-Json
if ($wrong.firewall_ok) { throw 'UDP incorrectly reported as TCP' }
Write-Output 'PASS: explicit firewall diagnostic does not report UDP as configured'
Write-Output '4 scenarios passed (mock cmdlets; not a real Windows firewall test).'
