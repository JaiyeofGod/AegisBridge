# Pure validation tests on a disposable Windows runner. Does not install or start services.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/../deploy/local/windows-agent.ps1"
function Assert-Equal($Actual, $Expected) {
    if ($Actual -cne $Expected) { throw 'Unexpected validation result' }
}
function Assert-Rejected([scriptblock]$Action) {
    $rejected = $false
    try { & $Action | Out-Null } catch { $rejected = $true }
    if (-not $rejected) { throw 'Unsafe input was accepted' }
}
$raw = '001 ci-device 192.168.56.11/32 ' + ('a' * 64)
$token = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($raw))
$key = Convert-EnrollmentKey $token
Assert-Equal $key.Source '192.168.56.11'
Assert-Equal $key.Record $raw
Assert-Rejected { Convert-EnrollmentKey 'invalid!' }
Assert-Rejected { Convert-EnrollmentKey ([Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes('000 ci-device any ' + ('a' * 64)))) }
Assert-Rejected { Get-PrivateIPv4 '8.8.8.8' }
Assert-Rejected { Get-PrivateIPv4 '192.168.56.10;bad' }
Assert-Rejected { Assert-LabRoute '192.168.56.10' 'any' }
Assert-Rejected { Assert-LabRoute '127.0.0.1' '192.168.56.11' }
Assert-LabRoute '127.0.0.1' 'any'
$config = '<ossec_config><client><server><address>MANAGER_IP</address><port>1514</port><protocol>tcp</protocol></server></client></ossec_config>'
Assert-Equal (Convert-AgentConfig $config '192.168.56.10') ($config.Replace('MANAGER_IP','192.168.56.10'))
Assert-Rejected { Convert-AgentConfig ($config.Replace('1514','1515')) '127.0.0.1' }
Assert-Rejected { Convert-AgentConfig ($config.Replace('MANAGER_IP','other.example')) '127.0.0.1' }
Assert-Rejected { Convert-AgentConfig ($config.Replace('</client>','<server/></client>')) '127.0.0.1' }
Assert-Rejected { Invoke-LocalEnrollment }
Write-Host 'PASS native Windows key validation, private address, configuration and approval checks'
# Exercise selected route decisions using deterministic Windows cmdlet-shaped fixtures.
function Get-NetIPAddress { param($AddressFamily, $IPAddress, $ErrorAction) [pscustomobject]@{ InterfaceIndex=7; AddressState='Preferred'; PrefixLength=24 } }
function Get-NetRoute { param($InterfaceIndex, $ErrorAction) if ($script:DefaultRoute) { [pscustomobject]@{DestinationPrefix='0.0.0.0/0'} } }
function Find-NetRoute {
    param($RemoteIPAddress, $ErrorAction)
    [pscustomobject]@{ InterfaceIndex=7; DestinationPrefix="192.168.56.0/24"; NextHop=$script:NextHop }
    [pscustomobject]@{ IPAddress='192.168.56.11' }
}
$script:DefaultRoute = $false
$script:NextHop = '0.0.0.0'
Assert-LabRoute '192.168.56.10' '192.168.56.11'
Assert-Rejected { Assert-LabRoute '192.168.57.10' '192.168.56.11' }
Assert-Rejected { Assert-LabRoute '192.168.56.255' '192.168.56.11' }
$script:DefaultRoute = $true
Assert-Rejected { Assert-LabRoute '192.168.56.10' '192.168.56.11' }
$script:DefaultRoute = $false
$script:NextHop = '192.168.56.1'
Assert-Rejected { Assert-LabRoute '192.168.56.10' '192.168.56.11' }
Write-Host 'PASS native Windows route policy fixtures'

$name = 'wazuh-agent-4.14.12-1.msi'
$digest = 'a' * 128
Assert-Equal (Read-VendorChecksum "$digest  $name" $name) $digest
Assert-Equal (Read-VendorChecksum "$digest" $name) $digest
Assert-Equal (Read-VendorChecksum "SHA512 ($name) = $digest" $name) $digest
Assert-Rejected { Read-VendorChecksum "$digest  other.msi" $name }
Assert-Rejected { Read-VendorChecksum "bad  $name" $name }
Assert-Equal (Read-VendorChecksum "SHA512 hash of $name`r`n$digest`r`nCertUtil: command completed." $name) $digest
Assert-Rejected { Read-VendorChecksum "$digest $digest" $name }
Write-Host 'PASS native Windows vendor checksum validation'
