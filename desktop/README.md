# AegisBridge local desktop preview

This Tauri desktop shell opens a bundled local workspace selection page. It can navigate only to its own bundled asset origin and the loopback Demo/Live web services on ports 8787/8788. No hosted URL or build-time hosted origin override is supported; pop-up windows are denied, and there are no desktop IPC capabilities granted to the web UI.

Start the appropriate local services using the source launcher documented in the [main README](../README.md). Open the desktop shell and choose Live or Demo. If the services are not running, start them and reopen the shell. This preview does not yet provision dependencies, start/stop services, provide graphical account setup, or package the backend and offline runtime. The Windows preview embeds the offline WebView2 installer instead of the network bootstrapper; complete offline service packaging and real Windows install validation remain exit gates.

## Build packages (development only)

Use a platform with Tauri build prerequisites, Rust, Node and Tauri CLI v2. From this directory:

```sh
tauri icon mark.svg
cargo test
tauri build
```

GitHub's disposable build matrix verifies Linux deb/rpm, Windows NSIS, and universal macOS dmg previews on push and PR. No real account, recovery key or monitoring data is included. These are developer previews, not finished offline release installers. See [ROADMAP Phase 1](../docs/project/ROADMAP.md) and [local-only decision](../docs/decisions/ADR-022-local-only-distribution.md).
