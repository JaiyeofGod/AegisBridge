# Local unattended assurance (operator opt-in)

No automatic service installation, router reconfiguration, active scanning of a
home network, or MFA requirement is introduced. Use the single local workspace.
The service is Linux-only (systemd and fcntl). Run under a dedicated non-root OS
account with only the necessary input access and a private state directory.
The local API account needs the relevant import/export permissions; use the narrowest role with the necessary permissions. Treat its credentials
as sensitive. Do not put them in service arguments, environment or source control.

Example systemd service settings (replace all paths and the account):
```ini
[Service]
User=aegis-monitor
WorkingDirectory=/opt/AegisBridge
StateDirectory=aegis-monitor
StateDirectoryMode=0700
LoadCredentialEncrypted=local-account:/etc/credstore.encrypted/aegis-monitor.cred
ExecStart=/usr/bin/python3 -m deploy.local.monitor_service --kind suricata --source /var/log/suricata/eve.json --state /var/lib/aegis-monitor --subnet 192.168.1.0/24 --sensor lab --interface lan --interval 300 --authorized
Restart=on-failure
RestartSec=60
RestartPreventExitStatus=2
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
```
Provision the encrypted systemd credential securely with JSON containing exactly
email and password. Never log it or paste it into a shell command. One service
per source, with a distinct private StateDirectory. Do not delete checkpoints
to conceal an input failure. Rotated Suricata EVE requires deliberate operator
checkpoint transition; automatic rotation is not implemented.

OpenWrt: select kind openwrt, use --source for a private writable snapshot path,
and optionally --router-config for a private JSON file with address (explicit
IPv4 within authorized subnet), user, identity (absolute private SSH key path)
and known_hosts (absolute independently verified pinned host key file). Use a
router-side account/key restricted to the fixed read-only
`ubus call luci-rpc getDHCPLeases` command; do not use a general-purpose admin
key. OpenWrt versions without this RPC are unsupported. A pre-exported native
JSON snapshot is also accepted. No hostname or MAC is forwarded. DHCP addresses
are observations, not proof of device liveness. SSH failure stops the service for
operator review. Other router vendors require separate implementations.

Sigma: use kind sigma, --source pointing at authorized YAML, --rules-sha256
from a separately verified rule pack, --event-source wazuh or suricata, and a
dedicated state directory. Run the service with the Python interpreter in the
verified Sigma venv. Every poll evaluates an entire bounded recent metadata
window, not a unique streaming event; overlapping windows may report repeated
matches. Truncated exports fail closed. No raw event, Wazuh rule deployment,
active response or claim of independently validated detection is made.

CI creates a target-specific Linux Python 3.12 wheelhouse, installs it with
no index and required hashes, runs the actual matcher, and publishes a
short-lived CI artifact. Independently verify the lock digest before installing:
```sh
python -m deploy.local.wheelhouse verify ./sigma-wheels --sha256 VERIFIED_DIGEST
python3.12 -m venv ./sigma-venv
./sigma-venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --no-deps --require-hashes --find-links ./sigma-wheels -r ./sigma-wheels/requirements.lock
./sigma-venv/bin/python -m pip check
```
Not a production-signed installer or general cross-platform dependency bundle.

CI also builds the actual web and API images and scans their archives using a pinned Trivy
image and vendor database with the scan container network disabled. It verifies
OS package inventory and publishes digest-bound CI reports, not absence of vulnerabilities or every build-stage layer.
The image builds apply available vendor OS security updates before application layers. Existing offline images do not update; build and verify new media while connected. Review findings and database freshness; remediation must be independently
validated. Physical router, unattended service, offline install, signed media,
and endpoint acceptance remain operator gates. ISO/IEC and PCI reference
imports require authorized source material; the application does not distribute
licensed catalogs or certify compliance.
