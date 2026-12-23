# Offline release and recovery checklist

AegisBridge is local-first. The installer and endpoint media are previews
until real target OS and complete dependency acceptance. Do not distribute
an unsigned preview as a production installer. Never package workspace
data, credentials, agent keys or recovery keys.

## Prepare and verify release media

On a trusted build host use the existing offline bundle, runtime media and
release assembly commands in the main README. Obtain authorized vendor
packages and independently verify their publisher signatures and digests.
Use a fresh release directory for each version and OS/architecture.
The exact manifest SHA-512 is retained through a separate trusted channel.

Optional additional release authenticity uses an operator-controlled
Ed25519 key pair outside the media and a separately authenticated public-key
fingerprint. OpenSSL must already be trusted and installed on the verifier.

```sh
python3 -m deploy.local.release_signature fingerprint /private/release-public.pem
python3 -m deploy.local.release_signature sign /media/release --target linux/amd64 --sha512 RELEASE_DIGEST --private-key /private/release-signing.pem --public-key /private/release-public.pem --fingerprint TRUSTED_KEY_PIN
python3 -m deploy.local.release_signature verify /media/release --target linux/amd64 --public-key /private/release-public.pem --fingerprint TRUSTED_KEY_PIN
```

Replace all capitalized placeholders with independently trusted values.
The verifier checks the signature, target, nested manifests, exact media tree
and all package bytes. Use its verified SHA-512 with the existing setup
wizard. The wizard itself does not yet enforce signatures and this does not
replace Windows Authenticode, macOS notarization or native package trust.
A successful signature check is not proof that package content is safe.

## Cold backup, encryption and restore

Use the existing application cold backup and managed Wazuh cold backup
separately; stop the relevant services and retain the catalog SHA-512 on
secure offline storage. Keep the original backup until a restore drill is
complete. Backups contain private data and secrets.

The optional CMS envelope encrypts an existing verified cold backup to an
independently pinned RSA recipient certificate (OpenSSL AES-256-GCM,
RSA-OAEP SHA-256). Use a trusted local certificate and protect its private
key offline. No keys are generated automatically or uploaded.

```sh
python3 -m deploy.local.encrypted_backup fingerprint /private/backup-cert.pem
python3 -m deploy.local.encrypted_backup seal /private/cold-backup /private/backup.cms --sha512 BACKUP_DIGEST --certificate /private/backup-cert.pem --fingerprint TRUSTED_CERT_PIN
python3 -m deploy.local.encrypted_backup open /private/backup.cms /private/fresh-recovered-backup --sha512 BACKUP_DIGEST --certificate /private/backup-cert.pem --fingerprint TRUSTED_CERT_PIN --private-key /private/backup-key.pem
```

The decryptor authenticates the envelope before extracting to a new
directory, validates the cold backup catalog and bytes and never starts or
overwrites the workspace. It uses a temporary plaintext archive in the
chosen destination's parent; use encrypted private local storage with enough
space (approximately twice the plaintext size during extraction). Original
cold backups are not automatically encrypted or deleted. The 64 GiB default
bound can be explicitly changed with `--max-bytes`. Use existing fresh-target
restore instructions afterwards; no automatic data overwrite or migration.

## Acceptance matrix (pending on physical hardware)

For each claimed Windows, Intel/Apple Silicon macOS and Linux target:
1. Record version, architecture, installer signature and complete media digest.
2. Confirm OS/runtime prerequisites with network disconnected; no downloads.
3. Install, initialize local administrator, retain private recovery file.
4. Open local UI, test keyboard navigation/reduced motion and sign-in performance.
5. Enroll a separately authorized endpoint, inspect asset health and benign alert.
6. Verify offline update, rollback and data preservation on disposable workspace.
7. Cold backup application and Wazuh, encrypt if supported, restore fresh target.
8. Uninstall application containers while preserving existing data by default.
9. Independently check firewall/DNS/connection observations with WAN denied.
10. Record errors, storage requirements, timing and unsupported conditions.

CI exercises cached runtime/installer previews, synthetic data, migration,
consistency and local network boundary checks, not this physical matrix.
If the local indexer is unavailable, start the managed Wazuh stack first;
observe agent heartbeats and wait for the next monitoring snapshot. Do not
disable TLS validation or bypass authorization to make a check green.
