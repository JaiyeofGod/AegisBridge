"""Local-only, explicitly authorized manager registration and private key export."""
import base64
import binascii
import os
import re
import subprocess
import time
from pathlib import Path

from deploy.local import lab_network, wazuh

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
ROW = re.compile(r"^\s*ID: (\d+), Name: ([^,]+), IP: ([^,\n]+)(?:,.*)?$")
KEY = re.compile(r"[A-Za-z0-9+/]+={0,2}")


def validate_name(name):
    if not NAME.fullmatch(name or ""):
        raise ValueError("Use a lowercase device name of 1–63 letters, digits or hyphens.")
    return name


def decode_key(token):
    """Validate the vendor's base64 ID/name/address/secret record without logging it."""
    if len(token) > 1024 or not KEY.fullmatch(token):
        raise ValueError("Invalid enrollment key format.")
    try:
        fields = base64.b64decode(token, validate=True).decode("ascii").split()
    except (ValueError, UnicodeError, binascii.Error):
        raise ValueError("Invalid enrollment key format.") from None
    if (len(fields) != 4 or not re.fullmatch(r"\d{3,}", fields[0])
            or int(fields[0]) == 0 or not NAME.fullmatch(fields[1])
            or not re.fullmatch(r"[0-9a-fA-F]{64}", fields[3])):
        raise ValueError("Invalid enrollment key format.")
    lab_network.key_ip(fields[2])
    return tuple(fields)


def manager_call(stack, *args):
    return wazuh.compose(stack, "exec", "-T", "wazuh.manager", *args,
                         capture_output=True, timeout=30).stdout


def listed(output, name):
    return [(match[1], match[2]) for line in output.splitlines()
            if (match := ROW.fullmatch(line)) and match[2].casefold() == name.casefold()]


def register(name, approved, *, agent_ip=None):
    """Create a new identity; never replace or export an existing agent."""
    if not approved:
        raise ValueError("Use --apply only for a device you own or administer.")
    name = validate_name(name)
    wazuh.check_local_docker()
    stack = wazuh.validated_home()
    wazuh.check_enrollment_daemon(stack)
    source = str(lab_network.private_ip(agent_ip)) if agent_ip else "any"
    if agent_ip:
        lab_network.verify_registration(stack, source)
    directory = stack.parent / "enrollment"
    wazuh.private_directory(directory)
    destination = directory / (name + ".key")
    # Exclusive creation also serializes same-name requests. Never overwrite a key.
    try:
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError("A private key file already exists for this name; do not overwrite it.") from None
    complete = False
    try:
        with os.fdopen(fd, "w") as out:
            if listed(manager_call(stack, "/var/ossec/bin/manage_agents", "-l"), name):
                raise ValueError("Agent name already exists; no key was exported.")
            manager_call(stack, "/var/ossec/bin/manage_agents", "-a", source, "-n", name)
            # Confirm a durable database entry, not just a line in client.keys.
            for _ in range(30):
                matches = listed(manager_call(stack, "/var/ossec/bin/agent_control", "-l"), name)
                if len(matches) == 1 and matches[0][1] == name:
                    break
                if len(matches) > 1:
                    raise ValueError("Ambiguous agent registration; inspect the local manager.")
                time.sleep(2)
            else:
                raise ValueError("Registration was not confirmed; inspect agents before retrying.")
            agent_id = matches[0][0]
            output = manager_call(stack, "/var/ossec/bin/manage_agents", "-e", agent_id)
            candidates = []
            for line in output.splitlines():
                token = line.strip()
                try:
                    fields = decode_key(token)
                except ValueError:
                    continue
                if fields[:2] == (agent_id, name) and lab_network.key_ip(fields[2]) == source:
                    candidates.append(token)
            if len(candidates) != 1:
                raise ValueError("Manager returned no unique matching key; inspect agents before retrying.")
            out.write(candidates[0] + "\n")
            out.flush()
            os.fsync(out.fileno())
        complete = True
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Registration did not complete; inspect agents before retrying.") from None
    finally:
        if not complete:
            destination.unlink(missing_ok=True)
    print(f"Registered {name} (ID {agent_id}). Private key saved to {destination}.")
    print("The endpoint is not connected yet. Do not share the key.")
    return destination



STATUS_ROW = re.compile(r"^\s*ID: (\d+), Name: ([^,]+), IP: ([^,]+), ([^,\n]+)\s*$")


def observed_status(output, name, agent_id):
    """Read only the specified registered identity; never infer absence as active."""
    matches = [match.groups() for line in output.splitlines()
               if (match := STATUS_ROW.fullmatch(line))
               and (match[1] == agent_id or match[2].casefold() == name.casefold())]
    if len(matches) != 1 or matches[0][:2] != (agent_id, name):
        raise ValueError("Agent identity is absent or ambiguous; verify registration on the manager.")
    return {"Active": "active", "Disconnected": "disconnected", "Never connected": "never_connected",
            "Pending": "pending"}.get(matches[0][3].strip(), "unknown")


def wait_active(name, agent_id, seconds=120):
    """Bounded retry of manager status, not an endpoint command or new enrollment."""
    name = validate_name(name)
    if not re.fullmatch(r"\d{3,8}", agent_id or "") or int(agent_id) == 0:
        raise ValueError("Enter the registered non-manager agent ID.")
    if type(seconds) is not int or not 0 <= seconds <= 300:
        raise ValueError("Wait duration must be 0–300 seconds.")
    wazuh.check_local_docker()
    stack = wazuh.validated_home()
    deadline = time.monotonic() + seconds
    while True:
        state = observed_status(manager_call(stack, "/var/ossec/bin/agent_control", "-l"), name, agent_id)
        if state == "active":
            print(f"PASS {name} (ID {agent_id}) is Active on the manager; inventory polling may take longer.")
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(f"NOT READY {name} (ID {agent_id}): {state}. Check local service and isolated TCP 1514 routing; retry without re-enrolling.")
            return False
        time.sleep(min(5, remaining))
