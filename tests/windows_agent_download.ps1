# No service installation or endpoint data; verify public vendor bytes only.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/../deploy/local/windows-agent.ps1"
$name = "wazuh-agent-$script:AgentVersion-1.msi"
$base = 'https://packages.wazuh.com/4.x/'
$stage = Join-Path ([IO.Path]::GetTempPath()) ('aegis-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    $checksum = Join-Path $stage "$name.sha512"
    $file = Join-Path $stage $name
    Save-VendorFile ($base + "checksums/wazuh/$script:AgentVersion/$name.sha512") $checksum 4096
    $raw = [IO.File]::ReadAllText($checksum)
    try { $expected = Read-VendorChecksum $raw $name }
    catch {
        # This is a public vendor checksum, never an enrollment credential.
        Write-Host ('Public vendor checksum format (escaped): ' + (ConvertTo-Json -Compress -InputObject $raw))
        throw
    }
    Save-VendorFile ($base + "windows/$name") $file 268435456
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA512).Hash -ine $expected) { throw 'Package checksum mismatch.' }
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(?i)(^|,\s*)CN="?Wazuh, Inc"?($|,)') { throw 'Vendor signature verification failed.' }
    Write-Host 'PASS official Windows MSI checksum and publisher'
} finally { Remove-Item -LiteralPath $stage -Recurse -Force }
