# AegisBridge

AegisBridge helps security teams track assets, investigate alerts, prioritize vulnerabilities and collect evidence for audits. It brings security operations and governance, risk and compliance (GRC) into one workspace. A separate cyber range catalog maps lab systems and their relationships.

## Run the local demo

You need Git, Python 3.9+ and a running Docker installation with Compose v2.20+ and Linux containers. Use Docker Desktop on macOS or Windows, or Docker Engine with the Compose plugin on Linux.

Clone the repository once using an account with access.

```sh
git clone https://github.com/JaiyeofGod/AegisBridge.git
cd AegisBridge
```

Run the commands for your system from the repository folder. The first start downloads dependencies, builds the app and loads simulated data.

| System | Start | Show password | Stop |
| --- | --- | --- | --- |
| macOS | `python3 start.py` | `python3 start.py password` | `python3 start.py stop` |
| Windows PowerShell | `py -3 start.py` | `py -3 start.py password` | `py -3 start.py stop` |
| Linux | `python3 start.py` | `python3 start.py password` | `python3 start.py stop` |

Open [AegisBridge](http://127.0.0.1:8787) and sign in as **amara.okonkwo@aegisbridge.example** with the generated password.

Stopping keeps your data. Keep `.env.aegis-demo.local` private and save it with your backups. For troubleshooting, replace `stop` with `status` or `logs`. Use the demo on a trusted computer with sample data only.

## Self-hosted workspace preview

The separate self-hosted stack runs on one workstation, without a cloud account. It is a legacy preview; use only disposable test data until local acceptance is complete.

- Windows: `powershell -File scripts/setup-selfhosted.ps1`
- Linux/macOS: `sh scripts/setup-selfhosted.sh`
- Open `http://127.0.0.1:8080` after setup. Follow [self-hosted deployment](docs/deployment/SELF_HOSTED.md) for first-account bootstrap and local backups.
- Keep `.env.selfhosted` private; do not share credentials. The application backend network is internal by default.

## Other installation options

- [Desktop preview](desktop/README.md) for an existing hosted service. Package manager releases are pending.
- [Production deployment with Coolify](docs/deployment/COOLIFY_DEPLOYMENT.md) for a shared server.
