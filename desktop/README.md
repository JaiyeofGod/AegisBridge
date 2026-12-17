# AegisBridge desktop preview

> **Historical preview — superseded by [ADR-022](../docs/decisions/ADR-022-local-only-distribution.md).** This document describes a legacy hosted-service workflow, not a supported release deployment path. Do not execute the hosted setup. The current native offline installer and local release acceptance requirements are in [ROADMAP.md](../ROADMAP.md).

The Tauri client opens an existing AegisBridge web deployment in a native window. It requires network access and an account on that server. It does not install a server, collect endpoint data or grant the hosted page native commands.

## Build installers

1. In GitHub Actions, select **Desktop preview** and **Run workflow** on a trusted revision.
2. Enter the HTTPS origin of your deployed web UI, such as `https://security.example.org`. Use a trusted domain you control. Leave out credentials, paths and the API address. Each build connects only to that web origin for top-level navigation.
3. Download the artifact for your platform from the completed run and extract it. Confirm the source revision and target server with the builder before installing.

| Platform | Preview artifact |
| --- | --- |
| Intel or Apple silicon Mac | Open the universal DMG and drag AegisBridge to Applications. |
| Windows x64 | Run the extracted NSIS EXE installer. |
| Debian or Ubuntu x64 | From a directory containing only the verified package, run `sudo apt install ./*.deb`. |
| Fedora x64 | From a directory containing only the verified package, run `sudo dnf install ./*.rpm`. |

Preview builds lack publisher signing and Apple notarization. If your OS blocks a preview, use the browser version. Keep OS protections enabled.

## Release plan

- Verify each installer on a clean machine, including sign-in, sign-out, deep links, evidence downloads and an upgrade. Verify the browser demo separately with the Local installation workflow.
- Review and lock the Rust and CLI dependencies, configure protected signing credentials and notarize macOS builds. Publish versioned installers with verified checksums and a documented server origin.
- Submit the signed packages to Homebrew and WinGet, and host signed APT and RPM repositories. Add verified update delivery before enabling automatic updates.

No public package names or update channels are reserved by this preview.
