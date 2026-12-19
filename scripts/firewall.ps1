param([Parameter(Mandatory=$true)][string]$Program, [switch]$Remove)
$ErrorActionPreference = 'Stop'
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Administrator permission is required only to manage these two firewall rules.'
    }
    if (!(Test-Path -LiteralPath $Program -PathType Leaf)) { throw 'Program does not exist.' }
    $names = @('SnipGallery-Private-8765', 'SnipGallery-Block-8765')
    foreach ($name in $names) {
        Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    }
    if (!$Remove) {
        # No fixed LAN subnet. Windows dynamically evaluates LocalSubnet.
        New-NetFirewallRule -Name $names[0] -DisplayName 'SnipGallery - Private LAN only (8765)' `
            -Direction Inbound -Action Allow -Enabled True -Profile Private -Protocol TCP `
            -LocalPort 8765 -Program $Program -RemoteAddress LocalSubnet -EdgeTraversalPolicy Block | Out-Null
        New-NetFirewallRule -Name $names[1] -DisplayName 'SnipGallery - Block Public and Domain (8765)' `
            -Direction Inbound -Action Block -Enabled True -Profile Public,Domain -Protocol TCP `
            -LocalPort 8765 -Program $Program -RemoteAddress Any -EdgeTraversalPolicy Block | Out-Null
        Write-Host 'Created private-LAN allow rule and public/domain block rule.'
        Write-Host 'The app also requires Windows Firewall to remain enabled.'
    }
    exit 0
} catch {
    Write-Host $_ -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
