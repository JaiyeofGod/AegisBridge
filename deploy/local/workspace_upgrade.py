"""Cold, data-preserving image upgrade and rollback for matching Compose config.

Both workspaces must be stopped. Shared infrastructure image changes and config
migrations are refused. New app images run against cloned volumes; originals and
old image identities are retained. A pending journal blocks ordinary startup
until explicitly rolled back. No volumes or user files are deleted.
"""
import json
import os
import re
import secrets
from pathlib import Path

from deploy.local import install_wizard as wizard, offline_bundle as bundle
from deploy.local import workspace_lifecycle as life
import start

JOURNAL = "upgrade.json"
SHARED = {"postgres:18", "valkey/valkey:8", "chrislusf/seaweedfs:4.48"}


def atomic_json(path, value):
    if wizard.linked(path) or (path.exists() and not path.is_file()):
        raise wizard.SetupError("Refusing an invalid upgrade state file.")
    temp = path.with_name("." + path.name + "-" + secrets.token_hex(12))
    try:
        start.private_write(temp, json.dumps(value, sort_keys=True) + "\n")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def journal(root):
    path = root / JOURNAL
    if wizard.linked(path):
        raise wizard.SetupError("Refusing a linked upgrade journal.")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > bundle.MAX_MANIFEST:
        raise wizard.SetupError("Invalid upgrade journal.")
    data = json.loads(path.read_text())
    validate_record(data)
    return data


def validate_record(data):
    try:
        if (set(data) != {"state", "old", "new", "original", "generation", "aliases", "token"}
                or data["state"] not in {"pending", "ready", "rolled_back"}
                or not re.fullmatch(r"[0-9a-f]{24}", data["token"])):
            raise ValueError
        old, new = data["old"], data["new"]
        for manifest in (old, new):
            if (set(manifest) != {"platform", "images", "configuration"}
                    or manifest["platform"] not in {"linux/amd64", "linux/arm64"}
                    or manifest["configuration"] != bundle.config_hashes()
                    or set(manifest["images"]) != set(bundle.IMAGES)
                    or any(not bundle.IMAGE_ID.fullmatch(v) for v in manifest["images"].values())):
                raise ValueError
        if old["platform"] != new["platform"] or any(old["images"][n] != new["images"][n] for n in SHARED):
            raise ValueError
        changed = sorted(n for n in bundle.IMAGES if old["images"][n] != new["images"][n])
        if not changed or data["aliases"] != {n: old_alias(data["token"], i) for i, n in enumerate(changed)}:
            raise ValueError
        modes, generations = data["original"], data["generation"]
        if not modes or set(modes) != set(generations) or set(modes) - set(wizard.URLS):
            raise ValueError
        for mode in modes:
            if set(modes[mode]) != {"db", "objects"} or set(generations[mode]) != {"db", "objects"}:
                raise ValueError
            for suffix in ("db", "objects"):
                base = "aegisbridge-" + mode + "_" + suffix
                if (not re.fullmatch(re.escape(base) + r"(?:_gen_[0-9a-f]{24})?", modes[mode][suffix])
                        or generations[mode][suffix] != base + "_gen_" + data["token"]
                        or modes[mode][suffix] == generations[mode][suffix]):
                    raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError):
        raise wizard.SetupError("Invalid or incompatible upgrade journal; no recovery changes attempted.") from None


def require_idle(root):
    state = journal(root)
    if state and state["state"] == "pending":
        raise wizard.SetupError("An interrupted update requires Roll back before using the workspace.")


def stopped(docker, mode):
    if docker.run("ps", "--filter", "label=com.docker.compose.project=aegisbridge-" + mode,
                  "--format", "{{.ID}}").strip():
        raise wizard.SetupError("Stop both workspaces before updating or rolling back.")


def inspect_volume(docker, mode, suffix, name):
    details = json.loads(docker.run("volume", "inspect", name))[0]
    labels = details.get("Labels") or {}
    if (details.get("Name") != name or details.get("Driver") != "local" or details.get("Options")
            or labels.get("com.docker.compose.project") != "aegisbridge-" + mode
            or labels.get("com.docker.compose.volume") != suffix):
        raise wizard.SetupError("Unrecognized data volume; no copy attempted.")


def clone_volume(docker, mode, suffix, original, new, image):
    inspect_volume(docker, mode, suffix, original)
    if new in docker.run("volume", "ls", "--format", "{{.Name}}").splitlines():
        raise wizard.SetupError("Unexpected existing upgrade volume; no copy attempted.")
    docker.run("volume", "create", "--label", "com.docker.compose.project=aegisbridge-" + mode,
               "--label", "com.docker.compose.volume=" + suffix, new)
    inspect_volume(docker, mode, suffix, new)
    # The old generation is mounted read-only; preserve numeric ownership and
    # permissions, and fail on either tar process. No network or bind mounts.
    docker.run("run", "--rm", "--pull", "never", "--network", "none", "--read-only",
               "--user", "0:0", "--mount", "type=volume,src=" + original + ",dst=/old,readonly",
               "--mount", "type=volume,src=" + new + ",dst=/new,volume-nocopy",
               "--entrypoint", "/bin/bash", image, "-ec",
               "set -o pipefail; tar -C /old -cpf - . | tar -C /new -xpf -")


def set_generation(root, mode, names):
    if mode not in wizard.URLS:
        raise wizard.SetupError("Invalid upgrade workspace.")
    # Validate through the same strict naming rule before switching.
    for suffix in ("db", "objects"):
        if not re.fullmatch(re.escape("aegisbridge-" + mode + "_" + suffix)
                            + r"(?:_gen_[0-9a-f]{24})?", names[suffix]):
            raise wizard.SetupError("Invalid volume generation.")
    path = root / ("compose-volumes-" + mode + ".json")
    if wizard.linked(path) or (path.exists() and not path.is_file()):
        raise wizard.SetupError("Invalid generated Compose override.")
    # Only this known derived file is removed, never Docker volumes.
    if path.exists():
        path.unlink()
    atomic_json(root / ("volumes-" + mode + ".json"), names)


def old_alias(token, index):
    return "aegisbridge-rollback:" + token + "-" + str(index)


def update(root, folder, digest, docker):
    root, folder = Path(root), Path(folder)
    if not root.is_dir() or wizard.linked(root):
        raise wizard.SetupError("Install a wizard-managed workspace first.")
    with wizard.locked_state(root):
        if journal(root):
            raise wizard.SetupError("Finish or roll back the previous update first.")
        target = bundle.read_manifest(folder, digest)
        modes, old = {}, None
        for mode in wizard.URLS:
            if not (root / (".env.aegis-" + mode + ".local")).is_file():
                wizard.detect_existing(docker, "aegisbridge-" + mode)
                continue
            stopped(docker, mode)
            _, current = life.installed(root, mode, docker)
            if old is not None and old != current:
                raise wizard.SetupError("Workspace image baselines disagree.")
            old = current
            modes[mode] = wizard.volume_names(root, mode)
        if not modes or old is None:
            raise wizard.SetupError("No wizard-managed workspace found.")
        new = {k: target[k] for k in ("platform", "images", "configuration")}
        if old["platform"] != new["platform"] or old["configuration"] != new["configuration"]:
            raise wizard.SetupError("Configuration or architecture migration is not supported.")
        if any(old["images"][name] != new["images"][name] for name in SHARED):
            raise wizard.SetupError("Shared runtime image changes require a separate migration.")
        changed = {name: identity for name, identity in old["images"].items()
                   if identity != new["images"][name]}
        if not changed:
            raise wizard.SetupError("The selected images are already installed.")
        token = secrets.token_hex(12)
        generations = {mode: {suffix: "aegisbridge-" + mode + "_" + suffix + "_gen_" + token
                              for suffix in names} for mode, names in modes.items()}
        aliases = {name: old_alias(token, index) for index, name in enumerate(sorted(changed))}
        if any(alias in docker.images() for alias in aliases.values()):
            raise wizard.SetupError("Rollback image alias already exists.")
        record = dict(state="pending", old=old, new=new, original=modes,
                      generation=generations, aliases=aliases, token=token)
        atomic_json(root / JOURNAL, record)
        # Persist the complete recovery plan before touching Docker or metadata.
        # If interrupted, require_idle blocks both normal Start and Install.
        for name, alias in aliases.items():
            docker.run("image", "tag", changed[name], alias)
        docker.verify_images({aliases[n]: changed[n] for n in changed}, old["platform"])
        for mode, names in modes.items():
            for suffix, original in names.items():
                stopped(docker, mode)
                clone_volume(docker, mode, suffix, original, generations[mode][suffix],
                             old["images"]["postgres:18"])
        # The trusted archive may replace only exact old application tags.
        bundle.import_bundle(folder, digest, docker, replace=changed)
        docker.verify_images(new["images"], new["platform"])
        for mode, names in generations.items():
            set_generation(root, mode, names)
        atomic_json(root / life.MARKER, new)
        record["state"] = "ready"
        atomic_json(root / JOURNAL, record)
    return {"message": "Update staged. Start your workspace to verify it. The previous images and original volumes are retained. Roll back if verification fails."}


def rollback(root, docker):
    root = Path(root)
    if not root.is_dir() or wizard.linked(root):
        raise wizard.SetupError("No wizard-managed installation exists.")
    with wizard.locked_state(root):
        record = journal(root)
        if not record or record["state"] == "rolled_back":
            raise wizard.SetupError("No pending update or rollback point found.")
        wizard.bind_engine(root, docker)
        old, new = record["old"], record["new"]
        marker = root / life.MARKER
        if wizard.linked(marker) or not marker.is_file() or json.loads(marker.read_text()) not in (old, new):
            raise wizard.SetupError("Installed image baseline differs from the upgrade journal.")
        for mode, names in record["original"].items():
            if wizard.volume_names(root, mode) not in (names, record["generation"][mode]):
                raise wizard.SetupError("Installed data generation differs from the upgrade journal.")
        for mode in wizard.URLS:
            stopped(docker, mode)
        # Refuse third-party image tag changes. Pending updates may have only
        # completed some retags; old immutable identities must still exist.
        actual = docker.images()
        for name, identity in old["images"].items():
            if name in actual and actual[name] not in {identity, new["images"][name]}:
                raise wizard.SetupError("Local image tags changed outside the updater.")
        record["state"] = "pending"
        atomic_json(root / JOURNAL, record)
        for name, alias in record["aliases"].items():
            identity = old["images"][name]
            if actual.get(name) == identity:
                continue
            docker.verify_images({alias: identity}, old["platform"])
            docker.run("image", "tag", identity, name)
        docker.verify_images(old["images"], old["platform"])
        for mode, names in record["original"].items():
            for suffix, name in names.items():
                inspect_volume(docker, mode, suffix, name)
            set_generation(root, mode, names)
        atomic_json(root / life.MARKER, old)
        record["state"] = "rolled_back"
        atomic_json(root / JOURNAL, record)
    return {"message": "Previous image and data generation selected. Start your workspace. Updated volumes were retained, not deleted."}


def finish(root, docker):
    root = Path(root)
    if not root.is_dir() or wizard.linked(root):
        raise wizard.SetupError("No wizard-managed installation exists.")
    with wizard.locked_state(root):
        wizard.bind_engine(root, docker)
        record = journal(root)
        if not record or record["state"] == "pending":
            raise wizard.SetupError("Resolve any interrupted update before finishing.")
        # Do not archive the rollback point before local verification of every
        # affected workspace against the selected generation.
        for mode in record["original"]:
            run, _ = life.installed(root, mode, docker)
            if mode == "live" and run(wizard.ACCOUNT + ["status"]).stdout.strip() != "ready":
                raise wizard.SetupError("Live account is not ready.")
            try:
                start.post_deploy(mode, run)
            except SystemExit:
                raise wizard.SetupError("Start and verify each updated workspace before finishing.") from None
        history = root / "upgrade-history"
        wizard.directory(history, private=True)
        destination = history / (record["token"] + ".json")
        if destination.exists() or wizard.linked(destination):
            raise wizard.SetupError("Upgrade history already exists.")
        # Keep previous generations and identity metadata; never delete them.
        (root / JOURNAL).rename(destination)
    return {"message": "Update history retained. Previous image tags and volumes were not removed."}
