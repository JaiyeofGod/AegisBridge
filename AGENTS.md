# Verification after changes

After each implementation, run the relevant tests and the fast deployment checks
(`python3 -m unittest discover -s tests -p 'test_deployment*.py' -v`).
After pushing, check the Post-deployment smoke tests run for that exact commit.
Investigate failures, retest fixes and report any pending or blocked checks.
Use disposable workspaces for tests that write data. Never use a user's installed
account, recovery key or monitoring data as test inputs.

# Product direction and checkpoints

Follow docs/project/MASTER_REQUIREMENTS.md, docs/project/ROADMAP.md and ADR-022. The 12-phase roadmap supersedes earlier phase numbers. No cloud, hosted runtime, external identity, relay, telemetry or automatic WAN feed/update calls in the release. Keep real data/keys/secrets on the local computer and authorized LAN. Native offline app installation is distinct from endpoint scripts. Use approved local/synthetic data only; hosted GitHub CI may use disposable fixtures and public package bytes only. Verify both push and PR checks for the exact final SHA, and do not merge live changes until applicable real-device gates pass. Maintain docs/project/PROJECT_STATUS.md with evidence and pending gates, not inferred successes.
