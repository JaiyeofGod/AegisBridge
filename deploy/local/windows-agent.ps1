# Local, explicitly authorized enrollment of a pinned Wazuh 4.14.12 Windows agent.
# Run from an elevated PowerShell on the endpoint. No remote execution or automatic elevation.
[CmdletBinding()]
param(
    [string]$KeyFile,
    [string]$ManagerIp = '127.0.0.1',
    [string]$Package,
    [string]$Sha512,
    [switch]$Download,
    [switch]$Apply
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:AgentVersion = '4.14.12'

function Get-PrivateIPv4([string]$Value) {
    if ($Value -notmatch '^(0|[1-9][0-9]{0,2})(\.(0|[1-9][0-9]{0,2})){3}$') { throw 'Use a private RFC1918 IPv4 address.' }
    $address = [System.Net.IPAddress]::Parse($Value)
    $b = $address.GetAddressBytes()
    if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
        throw 'Use a private RFC1918 IPv4 address.'
    }
    return $address.ToString()
}

function Convert-EnrollmentKey([string]$Token) {
    if ($Token.Length -gt 1024 -or $Token -cnotmatch '^[A-Za-z0-9+/]+={0,2}$') { throw 'Invalid enrollment key.' }
    try { $raw = [Text.Encoding]::ASCII.GetString([Convert]::FromBase64String($Token)) }
    catch { throw 'Invalid enrollment key.' }
    $fields = $raw.Trim() -split '\s+'
    if ($fields.Count -ne 4 -or $fields[0] -notmatch '^\d{3,8}$' -or [int]$fields[0] -eq 0 -or
        $fields[1] -cnotmatch '^[a-z0-9][a-z0-9-]{0,62}$' -or $fields[3] -notmatch '^[0-9a-fA-F]{64}$') { throw 'Invalid enrollment key.' }
    $source = $fields[2]
    if ($source -cne 'any') { $source = Get-PrivateIPv4 ($source -replace '/32$', '') }
    return @{ Source = $source; Record = ($fields -join ' ') }
}

function Convert-AgentConfig([string]$Original, [string]$Manager) {
    if ($Manager -ne '127.0.0.1') { $Manager = Get-PrivateIPv4 $Manager }
    # Preserve the vendor's formatting; XML parsing validates the intended single TCP server.
    $xml = New-Object System.Xml.XmlDocument
    $xml.XmlResolver = $null
    try { $xml.LoadXml('<aegis>' + $Original + '</aegis>') }
    catch { throw 'Cannot validate the agent configuration.' }
    $servers = $xml.SelectNodes('/aegis/ossec_config/client/server')
    if ($xml.SelectNodes('/aegis/ossec_config/client').Count -ne 1 -or $servers.Count -ne 1 -or
        $servers[0].SelectNodes('address').Count -ne 1 -or
        $servers[0].SelectNodes('port').Count -ne 1 -or $servers[0].SelectSingleNode('port').InnerText -ne '1514' -or
        $servers[0].SelectNodes('protocol').Count -ne 1 -or $servers[0].SelectSingleNode('protocol').InnerText -ne 'tcp') {
        throw 'Expected a single TCP port 1514 server.'
    }
    $address = $servers[0].SelectSingleNode('address').InnerText
    if ($address -eq $Manager) { return $Original }
    if ($address -cne 'MANAGER_IP' -or ([regex]::Matches($Original, '<address>MANAGER_IP</address>')).Count -ne 1) {
        throw 'Existing manager address differs; refusing to replace it.'
    }
    return $Original.Replace('<address>MANAGER_IP</address>', "<address>$Manager</address>")
}

function Assert-RegularFile([string]$Path) {
    $item = Get-Item -LiteralPath $Path
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Expected a regular local file.' }
    if ($item.FullName -notmatch '^[A-Za-z]:\\') { throw 'Use a local disk, not a network share.' }
    return $item
}

function Assert-PrivateAcl([string]$Path) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $allowed = @($identity, 'S-1-5-18', 'S-1-5-32-544')
    $acl = Get-Acl -LiteralPath $Path
    if ($allowed -notcontains $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value) { throw 'Key owner is not trusted.' }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq 'Allow' -and $allowed -notcontains $rule.IdentityReference.Value) {
            throw 'Key file permissions are too broad; restrict access to your account, SYSTEM and Administrators.'
        }
    }
}

function Read-PrivateKey([string]$Path) {
    $item = Assert-RegularFile $Path
    Assert-PrivateAcl $item.FullName
    $stream = [IO.File]::Open($item.FullName, 'Open', 'Read', 'None')
    try {
        if ($stream.Length -gt 1025) { throw 'Invalid enrollment key.' }
        $reader = New-Object IO.StreamReader($stream)
        try { return Convert-EnrollmentKey ($reader.ReadToEnd().Trim()) }
        finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}

function Assert-LabRoute([string]$Manager, [string]$Source) {
    if ($Manager -eq '127.0.0.1') {
        if ($Source -cne 'any') { throw 'Remote key requires the isolated manager IPv4.' }
        return
    }
    $Manager = Get-PrivateIPv4 $Manager
    if ($Source -eq 'any' -or $Source -eq $Manager) { throw 'Remote enrollment requires a distinct IP-restricted key.' }
    $local = @(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $Source -ErrorAction Stop)
    if ($local.Count -ne 1 -or $local[0].AddressState -ne 'Preferred') { throw 'Key address is not uniquely assigned to an active adapter.' }
    $idx = $local[0].InterfaceIndex
    $prefix = [int]$local[0].PrefixLength
    if ($prefix -gt 30) { throw 'Use a private multi-host subnet.' }
    $minPrefix = if ($Source.StartsWith('10.')) { 8 } elseif ($Source.StartsWith('192.168.')) { 16 } else { 12 }
    if ($prefix -lt $minPrefix) { throw 'The lab subnet must be entirely private.' }
    $defaults = @(Get-NetRoute -InterfaceIndex $idx -ErrorAction Stop | Where-Object { $_.DestinationPrefix -in @('0.0.0.0/0','::/0') })
    if ($defaults.Count) { throw 'Lab adapter must not have a default route.' }
    $selected = @(Find-NetRoute -RemoteIPAddress $Manager -ErrorAction Stop)
    $route = @($selected | Where-Object { $_.PSObject.Properties['NextHop'] })
    $chosen = @($selected | Where-Object { $_.PSObject.Properties['IPAddress'] })
    if ($route.Count -ne 1 -or $chosen.Count -ne 1 -or $route[0].InterfaceIndex -ne $idx -or
        $route[0].NextHop -ne '0.0.0.0' -or $route[0].DestinationPrefix -notmatch ('/' + $prefix + '$') -or $chosen[0].IPAddress -ne $Source) {
        throw 'Manager is not directly reachable from the key-assigned lab adapter.'
    }
    # MSFT_NetRoute exposes DestinationPrefix, not the address object's PrefixLength.
    $sourceBytes = [Net.IPAddress]::Parse($Source).GetAddressBytes()
    $managerBytes = [Net.IPAddress]::Parse($Manager).GetAddressBytes()
    $networkBytes = [Net.IPAddress]::Parse(($route[0].DestinationPrefix -split '/')[0]).GetAddressBytes()
    $hostAllZero = $true
    $hostAllOne = $true
    $sourceAllZero = $true
    $sourceAllOne = $true
    for ($i = 0; $i -lt 4; $i++) {
        $bits = [Math]::Max(0, [Math]::Min(8, $prefix - 8 * $i))
        $mask = 256 - [int][Math]::Pow(2, 8 - $bits)
        $hostMask = 255 - $mask
        if (($sourceBytes[$i] -band $mask) -ne $networkBytes[$i] -or ($managerBytes[$i] -band $mask) -ne $networkBytes[$i]) {
            throw 'Manager and endpoint must share the isolated subnet.'
        }
        if (($managerBytes[$i] -band $hostMask) -ne 0) { $hostAllZero = $false }
        if (($managerBytes[$i] -band $hostMask) -ne $hostMask) { $hostAllOne = $false }
        if (($sourceBytes[$i] -band $hostMask) -ne 0) { $sourceAllZero = $false }
        if (($sourceBytes[$i] -band $hostMask) -ne $hostMask) { $sourceAllOne = $false }
    }
    if ($hostAllZero -or $hostAllOne -or $sourceAllZero -or $sourceAllOne) { throw 'Use distinct usable host IPv4 addresses.' }
}

function Read-VendorChecksum([string]$Text, [string]$Name) {
    # The fixed per-package HTTPS checksum URL may publish a digest alone,
    # GNU sha512sum output, or BSD tagged output. Reject other filenames.
    $Text = $Text.Trim().TrimStart([char]0xFEFF)
    $plain = '\A([0-9a-fA-F]{128})\z'
    $gnu = '\A([0-9a-fA-F]{128})[ \t]+\*?' + [regex]::Escape($Name) + '\z'
    $bsd = '\ASHA512\s*\(' + [regex]::Escape($Name) + '\)\s*=\s*([0-9a-fA-F]{128})\z'
    if ($Text -match $plain -or $Text -match $gnu -or $Text -match $bsd) { return $Matches[1] }
    # Some Windows checksum exports use a labelled or multiline record.
    # Only a single digest is accepted from this pinned per-package URL,
    # and any MSI filename mentioned must be the exact expected name.
    $digests = [regex]::Matches($Text, '(?<![0-9a-fA-F])[0-9a-fA-F]{128}(?![0-9a-fA-F])')
    $names = [regex]::Matches($Text, '(?i)[a-z0-9_.-]+\.msi')
    if ($digests.Count -eq 1 -and $Text -notmatch '[<>]' -and $Text -notmatch '[^\x09\x0a\x0d\x20-\x7e]') {
        foreach ($candidate in $names) {
            if ($candidate.Value -ine $Name) { throw 'Invalid vendor checksum.' }
        }
        return $digests[0].Value
    }
    throw 'Invalid vendor checksum.'
}

function Save-VendorFile([string]$Url, [string]$Path, [long]$Maximum) {
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $handler.UseProxy = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $deadline = [Threading.CancellationTokenSource]::new(180000)
    try {
        $response = $client.GetAsync($Url, [Net.Http.HttpCompletionOption]::ResponseHeadersRead, $deadline.Token).GetAwaiter().GetResult()
        try {
            if ([int]$response.StatusCode -ne 200) { throw 'Vendor download failed.' }
            $length = $response.Content.Headers.ContentLength
            if ($null -ne $length -and ($length -le 0 -or $length -gt $Maximum)) { throw 'Invalid download size.' }
            $inputStream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            try {
                $output = [IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
                try {
                    $buffer = New-Object byte[] 65536
                    $total = 0L
                    while (($n = $inputStream.ReadAsync($buffer, 0, $buffer.Length, $deadline.Token).GetAwaiter().GetResult()) -gt 0) {
                        $total += $n
                        if ($total -gt $Maximum) { throw 'Download exceeds size limit.' }
                        $output.Write($buffer, 0, $n)
                    }
                    if ($total -eq 0 -or ($null -ne $length -and $length -ne $total)) { throw 'Incomplete download.' }
                } finally { $output.Dispose() }
            } finally { $inputStream.Dispose() }
        } finally { $response.Dispose() }
    } finally { $deadline.Dispose(); $client.Dispose() }
}

function Install-DownloadedAgent([string]$Root) {
    if ((Test-Path -LiteralPath $Root) -or (Get-Service WazuhSvc -ErrorAction SilentlyContinue)) { throw 'Existing Wazuh installation detected.' }
    $name = "wazuh-agent-$script:AgentVersion-1.msi"
    $base = 'https://packages.wazuh.com/4.x/'
    $stage = Join-Path (Split-Path $Root -Parent) ('AegisBridge-download-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $checksum = Join-Path $stage "$name.sha512"
        $file = Join-Path $stage $name
        Save-VendorFile ($base + "checksums/wazuh/$script:AgentVersion/$name.sha512") $checksum 4096
        $expected = Read-VendorChecksum ([IO.File]::ReadAllText($checksum)) $name
        Save-VendorFile ($base + "windows/$name") $file 268435456
        Install-PinnedAgent $file $expected $Root
    } finally { Remove-Item -LiteralPath $stage -Recurse -Force }
}

function Install-PinnedAgent([string]$Path, [string]$Expected, [string]$Root) {
    if ((Test-Path -LiteralPath $Root) -or (Get-Service WazuhSvc -ErrorAction SilentlyContinue)) { throw 'Existing Wazuh installation detected.' }
    $item = Assert-RegularFile $Path
    if ($item.Name -cne "wazuh-agent-$script:AgentVersion-1.msi" -or $Expected -notmatch '^[0-9a-fA-F]{128}$') { throw 'Select the pinned MSI and official SHA-512.' }
    $stage = Join-Path (Split-Path $Root -Parent) ('AegisBridge-agent-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $file = Join-Path $stage $item.Name
        Copy-Item -LiteralPath $item.FullName -Destination $file
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA512).Hash -ine $Expected) { throw 'Package checksum mismatch.' }
        $signature = Get-AuthenticodeSignature -LiteralPath $file
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(?i)(^|,\s*)CN="?Wazuh, Inc"?($|,)' ) { throw 'Vendor signature could not be verified.' }
        Get-ChildItem Env: | Where-Object { $_.Name -match '^(WAZUH_|OSSEC_)' } | ForEach-Object { Remove-Item -LiteralPath ('Env:' + $_.Name) }
        $process = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList "/i `"$file`" /norestart" -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw 'Vendor installer did not complete without a reboot; inspect before retrying.' }
    } finally { Remove-Item -LiteralPath $stage -Recurse -Force }
}

function Invoke-LocalEnrollment {
    if (-not $Apply) { throw 'Use -Apply only for a device you own or administer.' }
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open an administrator PowerShell; no automatic elevation.' }
    if ([Environment]::Is64BitOperatingSystem -eq $false -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'This installer supports native x64 Windows only.' }
    if (-not $KeyFile) { $script:KeyFile = Read-Host 'Private enrollment key file path (not the key itself)' }
    $key = Read-PrivateKey $KeyFile
    Assert-LabRoute $ManagerIp $key.Source
    $root = Join-Path ${env:ProgramFiles(x86)} 'ossec-agent'
    if ($Download -and ($Package -or $Sha512)) { throw '-Download replaces -Package and -Sha512.' }
    if ($Download) { Install-DownloadedAgent $root }
    elseif ($Package -or $Sha512) {
        if (-not $Package -or -not $Sha512) { throw 'Supply both package path and official SHA-512.' }
        Install-PinnedAgent $Package $Sha512 $root
    }
    $installed = @(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object {
        $_.PSObject.Properties['DisplayName'] -and $_.PSObject.Properties['DisplayVersion'] -and $_.DisplayName -match '^Wazuh( Agent)?$' -and $_.DisplayVersion -match '^4\.14\.9(?:[.-]1)?$'
    })
    if ($installed.Count -ne 1 -or (Get-Service WazuhSvc).Status -ne 'Stopped') { throw 'A pinned, installed and stopped agent is required.' }
    $config = Assert-RegularFile (Join-Path $root 'ossec.conf')
    $keys = Assert-RegularFile (Join-Path $root 'client.keys')
    if ($keys.Length -ne 0) { throw 'Existing agent identity; refusing to overwrite.' }
    Assert-PrivateAcl $keys.FullName
    $original = [IO.File]::ReadAllText($config.FullName)
    $updated = Convert-AgentConfig $original $ManagerIp
    $backup = $config.FullName + '.aegis-enrollment.bak'
    if ($updated -cne $original) {
        [IO.File]::Copy($config.FullName, $backup, $false)
    }
    # Write the vendor's documented single client.keys record into the existing ACL-protected file.
    # Exclusive access and a second length check prevent overwriting a concurrent enrollment.
    $stream = [IO.File]::Open($keys.FullName, 'Open', 'ReadWrite', 'None')
    try {
        if ($stream.Length -ne 0 -or (Get-Service WazuhSvc).Status -ne 'Stopped') { throw 'Agent state changed; inspect locally.' }
        $bytes = [Text.Encoding]::ASCII.GetBytes($key.Record + "`n")
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally { $stream.Dispose() }
    if ([IO.File]::ReadAllText($keys.FullName).Trim() -cne $key.Record) { throw 'Key import could not be confirmed.' }
    if ($updated -cne $original) {
        if ([IO.File]::ReadAllText($config.FullName) -cne $original) { throw 'Configuration changed; inspect locally.' }
        $temp = Join-Path $root ('.aegis-config-' + [Guid]::NewGuid().ToString('N'))
        try {
            [IO.File]::WriteAllText($temp, $updated, (New-Object Text.UTF8Encoding($false)))
            [IO.File]::Replace($temp, $config.FullName, $null)
        } finally {
            if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
        }
    }
    Start-Service WazuhSvc
    (Get-Service WazuhSvc).WaitForStatus('Running', [TimeSpan]::FromSeconds(30))
    Write-Host 'Agent service started. Verify Active status on the managed server.'
}

if ($MyInvocation.InvocationName -ne '.') {
    try { Invoke-LocalEnrollment }
    catch {
        # Never print a vendor process error or sensitive data from a key file.
        Write-Error 'Enrollment did not complete. Verify administrator approval, private key permissions, pinned package, isolated route and stopped agent. Existing identity and backups were not removed.' -ErrorAction Continue
        exit 1
    }
}
