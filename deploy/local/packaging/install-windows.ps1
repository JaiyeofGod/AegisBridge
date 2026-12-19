# Run from a trusted local checkout or independently verified release tooling.
# No downloads, execution-policy changes, automatic elevation or license acceptance.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Release,
    [Parameter(Mandatory = $true)][ValidatePattern('^[0-9a-fA-F]{128}$')][string]$Sha512,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-LocalEntry([string]$Path, [bool]$Directory) {
    $entry = Get-Item -LiteralPath $Path -Force
    if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($entry.PSIsContainer -ne $Directory)) {
        throw 'Missing, linked or unexpected release component.'
    }
    return $entry
}

if ($env:OS -ne 'Windows_NT' -or
    ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') -or
    $env:PROCESSOR_ARCHITEW6432 -eq 'ARM64') {
    throw 'The Windows release preview requires an x64 Windows host.'
}
$root = (Get-LocalEntry $Release $true).FullName
if ($root.StartsWith('\\')) { throw 'Use a local disk or removable media, not a network path.' }
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
if ($drive.DriveType -eq [IO.DriveType]::Network) { throw 'Do not use a mapped network drive.' }
$ancestor = (Get-Item -LiteralPath $root).Parent
while ($null -ne $ancestor) {
    if ($ancestor.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Linked release parent directories are not allowed.'
    }
    $ancestor = $ancestor.Parent
}
$index = Get-LocalEntry (Join-Path $root 'release.json') $false
if ($index.Length -gt 65536) { throw 'Invalid release catalog size.' }
$raw = [IO.File]::ReadAllBytes($index.FullName)
if ($raw.Length -gt 65536) { throw 'Invalid release catalog size.' }
$hasher = [Security.Cryptography.SHA512]::Create()
try { $actual = [BitConverter]::ToString($hasher.ComputeHash($raw)).Replace('-', '') }
finally { $hasher.Dispose() }
if ($actual -ine $Sha512) { throw 'Release catalog SHA-512 mismatch.' }
$catalog = [Text.Encoding]::UTF8.GetString($raw) | ConvertFrom-Json
if ($catalog.format -ne 1 -or $catalog.target -ne 'windows/amd64' -or
    $catalog.components.installer -cnotmatch '^[0-9a-f]{128}$') {
    throw 'Invalid Windows release catalog.'
}
$directory = (Get-LocalEntry (Join-Path $root 'installer') $true).FullName
$installer = Get-LocalEntry (Join-Path $directory 'AegisBridgeSetup-windows.exe') $false
# Stage on the local user disk before hashing or launching. No execution from
# removable media and no handling of credentials, Docker data or user volumes.
$stage = Join-Path $env:LOCALAPPDATA ('AegisBridgeSetup-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $stage
$previousRelease = $env:AEGIS_SETUP_RELEASE
$previousDigest = $env:AEGIS_SETUP_RELEASE_SHA512
try {
    $exe = Join-Path $stage 'AegisBridgeSetup-windows.exe'
    Copy-Item -LiteralPath $installer.FullName -Destination $exe
    $stream = [IO.File]::OpenRead($exe)
    $hasher = [Security.Cryptography.SHA512]::Create()
    try { $installerHash = [BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-', '') }
    finally { $hasher.Dispose(); $stream.Dispose() }
    if ($installerHash -ine $catalog.components.installer) {
        throw 'Native installer SHA-512 mismatch.'
    }
    if ($VerifyOnly) {
        Write-Output 'Verified Windows installer and trusted catalog. No installation performed.'
        return
    }
    $env:AEGIS_SETUP_RELEASE = $root
    $env:AEGIS_SETUP_RELEASE_SHA512 = $Sha512.ToLowerInvariant()
    Write-Output 'Verified Windows installer. Leave Launch AegisBridge Setup selected on the finish page.'
    $process = Start-Process -FilePath $exe -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw 'Native installer did not complete successfully.' }
} finally {
    $env:AEGIS_SETUP_RELEASE = $previousRelease
    $env:AEGIS_SETUP_RELEASE_SHA512 = $previousDigest
    Remove-Item -LiteralPath $stage -Recurse -Force
}
