# Verification after changes

After each implementation, run the relevant tests and the fast deployment checks
(`python3 -m unittest discover -s tests -p 'test_deployment*.py' -v`).
After pushing, check the Post-deployment smoke tests run for that exact commit.
Investigate failures, retest fixes and report any pending or blocked checks.
Use disposable workspaces for tests that write data. Never use a user's installed
account, recovery key or monitoring data as test inputs.
