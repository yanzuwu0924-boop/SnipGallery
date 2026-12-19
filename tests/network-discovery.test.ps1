# Run address discovery against mock Windows cmdlets.
$ErrorActionPreference = 'Stop'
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
$path = Join-Path $PSScriptRoot '../scripts/network.ps1'
$result = & $path | ConvertFrom-Json
if (($result.PSObject.Properties.Name -join ',') -ne 'adapters') { throw 'Unexpected discovery data' }
if ($result.adapters.Count -ne 1 -or $result.adapters[0].ip -ne '10.42.17.8') { throw 'Address detection failed' }
if (!$result.adapters[0].gateway -or $result.adapters[0].profile -ne 'Private') { throw 'Incorrect network details' }
Write-Output 'PASS: address discovery returns the expected local network data'
