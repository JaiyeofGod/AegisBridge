"""AegisBridge native offline setup preview (Python/Tk is bundled by release builds)."""
import argparse
import os
import queue
import shutil
import sys
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import webbrowser

from deploy.local import install_wizard as wizard
from deploy.local import offline_bundle as bundle
from deploy.local import prerequisites, release_media, release_signature, runtime_setup, workspace_lifecycle as lifecycle, workspace_upgrade


def find_docker():
    candidates = [shutil.which("docker")]
    if sys.platform == "darwin":
        candidates += ["/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                       "/Applications/Docker.app/Contents/Resources/bin/docker",
                       str(Path.home() / ".docker/bin/docker")]
    if os.name == "nt":
        candidates.append(str(Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Programs/DockerDesktop/resources/bin/docker.exe"))
        candidates.append(str(Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
                              / "Docker/Docker/resources/bin/docker.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    raise wizard.SetupError("Install and start a trusted local Docker engine with Compose first.")


def selected_release(folder, digest=None, public_key=None, fingerprint=None, *, require_signature=False):
    path = Path(folder).absolute()
    signature = path / release_signature.SIG
    if require_signature or signature.exists() or signature.is_symlink() or public_key or fingerprint:
        if not public_key or not fingerprint:
            raise ValueError("Signed media requires an independent public key and fingerprint.")
        verified, data = release_signature.verify(path, runtime_setup.target(), public_key, fingerprint.strip())
        if digest and verified != digest.strip().lower():
            raise ValueError("Release digest does not match verified signature.")
        return path, data
    if not digest:
        raise ValueError("Unsigned preview media requires its independent digest.")
    data = release_media.read_index(path, digest.strip())
    release_media.validate_components(path, data, verify_bytes=True)
    release_signature.exact_media(path, data, signed=False)
    return path, data


def startup_release(argv, env):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release")
    parser.add_argument("--release-sha512")
    parser.add_argument("--release-public-key")
    parser.add_argument("--release-fingerprint")
    parser.add_argument("--release-check", action="store_true")
    parser.add_argument("--require-signature", action="store_true", help="Require signed media in verification-only production preflight.")
    args = parser.parse_args(argv)
    folder, digest = args.release, args.release_sha512
    if not folder and not digest:
        folder, digest = env.get("AEGIS_SETUP_RELEASE"), env.get("AEGIS_SETUP_RELEASE_SHA512")
    public_key, fingerprint = args.release_public_key, args.release_fingerprint
    if bool(public_key) != bool(fingerprint) or bool(folder) != bool(digest or public_key) or (args.release_check and not folder):
        parser.error("Supply a release folder and its independent digest or public key and fingerprint.")
    if args.require_signature and (not args.release_check or not public_key):
        parser.error("Signed preflight requires --release-check and independent publisher trust.")
    return (selected_release(folder, digest, public_key, fingerprint, require_signature=args.require_signature) if folder else None), args.release_check


class App:
    def __init__(self, root, initial_release=None):
        self.root = root
        self.busy = False
        self.events = queue.Queue()
        self.result = None
        self.release = None
        root.title("AegisBridge | Local setup")
        root.geometry("860x780")
        root.minsize(800, 740)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 21, "bold"))
        style.configure("Section.TLabel", font=("TkDefaultFont", 12, "bold"))
        frame = ttk.Frame(root, padding=24)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="Install AegisBridge", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, text="Local setup · Application services only", foreground="#397b78").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 16))
        self.mode = tk.StringVar(value="live")
        ttk.Label(frame, text="Workspace", style="Section.TLabel").grid(row=2, column=0, sticky="w")
        modes = ttk.Frame(frame)
        modes.grid(row=2, column=1, columnspan=2, sticky="w")
        self.controls = []
        for mode, title in (("live", "Live"), ("demo", "Demo")):
            radio = ttk.Radiobutton(modes, text=title, value=mode, variable=self.mode, command=self.mode_changed)
            radio.pack(side="left", padx=(0, 16))
            self.controls.append(radio)
        self.values = {}
        self.inputs = {}
        for row, (key, title, obscured) in enumerate((
            ("directory", "Image bundle folder", False),
            ("digest", "Trusted manifest SHA-512", False),
            ("name", "Your name", False),
            ("organization", "Workspace name", False),
            ("email", "Local email", False),
            ("password", "Password", True),
            ("confirmation", "Confirm password", True),
        ), start=3):
            ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w", pady=7, padx=(0, 12))
            value = tk.StringVar()
            entry = ttk.Entry(frame, textvariable=value, show="•" if obscured else "")
            entry.grid(row=row, column=1, sticky="ew", pady=7)
            self.values[key], self.inputs[key] = value, entry
            self.controls.append(entry)
        self.browse = ttk.Button(frame, text="Browse…", command=self.choose)
        self.browse.grid(row=3, column=2, sticky="e", padx=(8, 0))
        self.controls.append(self.browse)
        self.media = ttk.Button(frame, text="Use release media", command=self.choose_release)
        self.media.grid(row=4, column=2, sticky="e", padx=(8, 0))
        self.controls.append(self.media)
        self.note = ttk.Label(frame, wraplength=650, text=(
            "Use a trusted local Docker engine and a previously obtained image bundle. "
            "Verify its manifest digest through a separate trusted source. Existing source-based "
            "installations are not taken over. Local Docker installation is available from verified media. On Linux, select Set up monitoring to add verified offline Wazuh media."
        ))
        self.note.grid(row=10, column=0, columnspan=3, sticky="w", pady=(10, 10))
        self.approval = tk.BooleanVar()
        consent = ttk.Checkbutton(frame, text="I authorize local image import and service startup.", variable=self.approval)
        consent.grid(row=11, column=0, columnspan=3, sticky="w")
        self.controls.append(consent)
        self.status = tk.StringVar(value="Choose a bundle and enter your account details. Leave account fields blank only to resume an existing setup.")
        ttk.Label(frame, textvariable=self.status, wraplength=650, justify="left").grid(
            row=12, column=0, columnspan=3, sticky="w", pady=12)
        self.bar = ttk.Progressbar(frame, mode="indeterminate")
        self.bar.grid(row=13, column=0, columnspan=3, sticky="ew")
        buttons = ttk.Frame(frame)
        buttons.grid(row=14, column=0, columnspan=3, sticky="e", pady=(12, 0))
        self.runtime = ttk.Button(buttons, text="Install runtime", command=self.install_runtime)
        self.runtime.pack(side="left", padx=(0, 8))
        self.controls.append(self.runtime)
        preflight = ttk.Button(buttons, text="Check prerequisites", command=self.check_prerequisites)
        preflight.pack(side="left", padx=(0, 8))
        self.controls.append(preflight)
        self.launch = ttk.Button(buttons, text="Open workspace", command=self.open_workspace, state="disabled")
        self.launch.pack(side="right", padx=(8, 0))
        self.install = ttk.Button(buttons, text="Verify and install", command=self.begin)
        self.install.pack(side="right")
        self.controls.append(self.install)
        maintenance = ttk.Frame(frame)
        maintenance.grid(row=15, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        for action, label in (("start", "Start"), ("stop", "Stop"), ("status", "Status"),
                              ("backup", "Back up"), ("restore", "Restore"), ("uninstall", "Remove services"), ("reset", "Recover account")):
            button = ttk.Button(maintenance, text=label, command=lambda a=action: self.maintain(a))
            button.pack(side="left", padx=(0, 5))
            self.controls.append(button)
        monitor = ttk.Button(frame, text="Set up monitoring (Linux)", command=self.setup_monitoring)
        monitor.grid(row=16, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.controls.append(monitor)
        updates = ttk.Frame(frame)
        updates.grid(row=17, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        for action, title in (("update", "Stage offline update"), ("rollback", "Roll back update"),
                              ("finish_update", "Finish update")):
            button = ttk.Button(updates, text=title, command=lambda a=action: self.maintain(a))
            button.pack(side="left", padx=(0, 8))
            self.controls.append(button)
        self.mode_changed()
        if initial_release:
            self.select_release(initial_release)
        self.root.after(100, self.poll)

    def mode_changed(self):
        for key in ("name", "organization", "email", "password", "confirmation"):
            self.inputs[key].configure(state="disabled" if self.mode.get() == "demo" else "normal")
            if self.mode.get() == "demo":
                self.values[key].set("")

    def choose(self):
        path = filedialog.askdirectory(parent=self.root, mustexist=True)
        if path:
            self.release = None
            self.values["directory"].set(path)

    def choose_release(self):
        folder = filedialog.askdirectory(parent=self.root, mustexist=True, title="Verified offline release")
        if not folder:
            return
        signature = Path(folder) / release_signature.SIG
        digest = public_key = fingerprint = None
        if signature.exists() or signature.is_symlink():
            public_key = filedialog.askopenfilename(parent=self.root, title="Choose independently trusted publisher public key")
            if not public_key:
                return
            fingerprint = simpledialog.askstring("Publisher trust", "Enter the independently trusted public-key SHA-256 fingerprint:", parent=self.root)
            if not fingerprint:
                return
        else:
            digest = simpledialog.askstring("Unsigned preview", "Enter the independently trusted release.json SHA-512:", parent=self.root)
            if not digest:
                return
        self.busy = True
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Verifying release media. Large image archives may take several minutes…")
        def work():
            try:
                self.events.put(("release", selected_release(folder, digest, public_key, fingerprint)))
            except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
                self.events.put(("error", "Release verification failed. Check publisher trust, digest, platform and components."))
        threading.Thread(target=work, daemon=False).start()

    def select_release(self, selection):
        folder, selected = selection
        self.release = selection
        self.values["directory"].set(str(folder / "application"))
        self.values["digest"].set(selected["components"]["application"])
        self.status.set("Release " + selected["version"] + " manifests verified. Enter account details and select Verify and install. If the local runtime is missing, setup will offer to install it from the release media.")

    def check_prerequisites(self):
        if self.busy:
            return
        try:
            values = {key: value.get() for key, value in self.values.items()}
            manifest = bundle.read_manifest(Path(values["directory"]), values["digest"].strip())
            executable = find_docker()
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.status.set(str(error) if isinstance(error, wizard.SetupError) else "Select a verified application bundle and install/start local Docker first.")
            return
        self.busy = True
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Checking local Docker resources and staging space…")
        def work():
            try:
                result = prerequisites.check(bundle.LocalDocker(executable=executable), manifest)
                self.events.put(("runtime", f"Local engine ready: {result['cpu']} CPUs, {result['memory_gib']} GiB RAM. "
                                 + ("Verified images cached." if result["cached"] else "Host staging space available. Image import will also require Docker disk space.")))
            except ValueError as error:
                self.events.put(("error", str(error)))
            except (Exception, SystemExit):
                self.events.put(("error", "Local Docker is unavailable. Start its service or complete vendor setup or reboot, then retry."))
        threading.Thread(target=work, daemon=False).start()

    def setup_monitoring(self):
        if self.busy:
            return
        if not sys.platform.startswith("linux"):
            self.status.set("Managed offline Wazuh currently requires a Linux host or Linux VM.")
            return
        if self.release and "wazuh" in self.release[1]["components"]:
            folder = self.release[0] / "wazuh"
            digest = self.release[1]["components"]["wazuh"]
        else:
            folder = filedialog.askdirectory(parent=self.root, mustexist=True, title="Verified Wazuh media")
            if not folder:
                return
            digest = simpledialog.askstring("Wazuh media verification", "Enter the independently trusted Wazuh manifest SHA-512:", parent=self.root)
            if not digest:
                return
        if not messagebox.askyesno("Install local monitoring",
                "Prepare verified local Wazuh services and restart Live to connect its read-only worker? Existing source-based Wazuh installations will not be taken over.",
                parent=self.root):
            return
        self.busy = True
        self.result = None
        self.launch.configure(state="disabled")
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Checking resources, media and local Wazuh services…")
        def work():
            try:
                docker = bundle.LocalDocker(executable=find_docker())
                result = lifecycle.setup_monitoring(wizard.default_state(), Path(folder), digest.strip(), docker)
                self.events.put(("maintenance", result))
            except (Exception, SystemExit):
                self.events.put(("error", "Monitoring setup did not complete. Check local engine resources, media and existing workspace. No volumes were removed."))
        threading.Thread(target=work, daemon=False).start()

    def maintain(self, action):
        if self.busy:
            return
        mode = self.mode.get()
        credentials = None
        restore_folder = restore_digest = update_folder = update_digest = None
        try:
            executable = find_docker()
        except wizard.SetupError as error:
            self.status.set(str(error))
            return
        if action == "update":
            if self.release:
                update_folder = self.release[0] / "application"
                update_digest = self.release[1]["components"]["application"]
            else:
                update_folder = filedialog.askdirectory(parent=self.root, mustexist=True, title="Verified update image bundle")
                if not update_folder:
                    return
                update_digest = simpledialog.askstring("Update verification", "Enter the independently trusted manifest SHA-512:", parent=self.root)
                if not update_digest:
                    return
            if not messagebox.askyesno("Stage local update",
                    "Stop both workspaces first. This will copy data to new local volumes and retain previous images and original volumes. The update requires disk space for full data copies and images. Proceed?",
                    parent=self.root):
                return
        if action == "rollback" and not messagebox.askyesno("Roll back local update",
                "Stop both workspaces first. Select the previous image and data generation? Changes since the update remain in the newer volumes, not in the restored workspace.",
                parent=self.root):
            return
        if action == "finish_update" and not messagebox.askyesno("Finish verified update",
                "Archive the rollback point after verifying every installed workspace? Previous volumes and images remain; the quick rollback action will no longer select them.",
                parent=self.root):
            return
        if action == "restore":
            restore_folder = filedialog.askdirectory(parent=self.root, mustexist=True, title="Select private backup folder")
            if not restore_folder:
                return
            restore_digest = simpledialog.askstring("Backup verification", "Enter the separately saved backup manifest SHA-512:", parent=self.root)
            if not restore_digest:
                return
            if not messagebox.askyesno("Restore local backup", "Restore into an unused workspace? Existing data will not be overwritten.", parent=self.root):
                return
        if action == "uninstall" and not messagebox.askyesno("Remove workspace services",
                "Remove local containers and networks? Your data volumes, images and recovery files will remain.", parent=self.root):
            return
        if action == "reset":
            if mode != "live":
                self.status.set("Recovery applies only to Live.")
                return
            email = simpledialog.askstring("Recovery", "Local administrator email:", parent=self.root)
            key = simpledialog.askstring("Recovery", "Current recovery key:", show="*", parent=self.root)
            password = simpledialog.askstring("Recovery", "New password (at least 12 characters):", show="*", parent=self.root)
            confirmation = simpledialog.askstring("Recovery", "Confirm new password:", show="*", parent=self.root)
            if not email or not key or not password or password != confirmation:
                self.status.set("Recovery cancelled or passwords did not match.")
                return
            credentials = dict(email=email, key=key.strip(), password=password)
        self.busy = True
        self.result = None
        self.launch.configure(state="disabled")
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Working with the selected local workspace…")
        def work():
            try:
                docker = bundle.LocalDocker(executable=executable)
                if action == "restore":
                    result = lifecycle.restore(wizard.default_state(), Path(restore_folder), restore_digest.strip(), docker)
                elif action == "update":
                    result = workspace_upgrade.update(wizard.default_state(), Path(update_folder), update_digest.strip(), docker)
                elif action == "rollback":
                    result = workspace_upgrade.rollback(wizard.default_state(), docker)
                elif action == "finish_update":
                    result = workspace_upgrade.finish(wizard.default_state(), docker)
                else:
                    result = lifecycle.execute(wizard.default_state(), mode, action, docker, credentials)
                self.events.put(("maintenance", result))
            except wizard.SetupError as error:
                self.events.put(("error", str(error)))
            except (Exception, SystemExit):
                self.events.put(("error", "Workspace operation did not complete. Check local Docker and installation state. Data volumes were retained."))
        threading.Thread(target=work, daemon=False).start()

    def install_runtime(self):
        if self.busy:
            return
        if self.release:
            folder = self.release[0] / "runtime"
            digest = self.release[1]["components"]["runtime"]
        else:
            folder = filedialog.askdirectory(parent=self.root, mustexist=True, title="Verified Docker runtime media")
            if not folder:
                return
            digest = simpledialog.askstring("Trusted runtime digest", "Enter the independently trusted SHA-512 of runtime.json:", parent=self.root)
            if not digest:
                return
        if not messagebox.askyesno("Install local Docker engine",
                "Install the verified vendor runtime on this computer? It may request administrator approval, vendor terms, prerequisites or a reboot. Existing application data will not be modified.",
                parent=self.root):
            return
        self.busy = True
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Verifying local runtime media. Follow any vendor or administrator prompts.")
        def work():
            try:
                runtime_setup.install(Path(folder), digest.strip(), authorized=True)
                self.events.put(("runtime", "Runtime installer finished. Complete vendor setup or reboot if required, then retry AegisBridge installation."))
            except (Exception, SystemExit):
                self.events.put(("error", "Runtime installation did not complete. Check the trusted media, vendor prerequisites and administrator approval. Existing AegisBridge data was not modified."))
        threading.Thread(target=work, daemon=False).start()

    def begin(self):
        if self.busy:
            return
        mode = self.mode.get()
        values = {key: value.get() for key, value in self.values.items()}
        try:
            if not self.approval.get():
                raise wizard.SetupError("Authorize the local installation first.")
            if not values["directory"] or not Path(values["directory"]).is_dir():
                raise wizard.SetupError("Select the verified image bundle directory.")
            if not bundle.DIGEST.fullmatch(values["digest"].strip().lower()):
                raise wizard.SetupError("Enter the separately trusted manifest SHA-512 (128 hexadecimal characters).")
            credentials = None
            if mode == "live" and any(values[k] for k in ("name", "organization", "email", "password", "confirmation")):
                credentials = wizard.validate_live(*(values[k] for k in ("name", "organization", "email", "password", "confirmation")))
            try:
                executable = find_docker()
            except wizard.SetupError:
                if self.release is None:
                    raise
                # No account or workspace mutation until the runtime is ready.
                # Consent and vendor dialogs still apply; do not keep credentials
                # in memory or on screen while a separate installer runs.
                self.values["password"].set("")
                self.values["confirmation"].set("")
                self.install_runtime()
                return
        except wizard.SetupError as error:
            self.status.set(str(error))
            return
        self.values["password"].set("")
        self.values["confirmation"].set("")
        self.busy = True
        self.result = None
        self.launch.configure(state="disabled")
        for control in self.controls:
            control.configure(state="disabled")
        self.bar.start(12)
        self.status.set("Checking the local installation…")
        def work():
            try:
                result = wizard.install(wizard.default_state(), mode, Path(values["directory"]),
                                        values["digest"].strip(), credentials,
                                        lambda message: self.events.put(("progress", message)),
                                        docker=bundle.LocalDocker(executable=executable))
                self.events.put(("done", result))
            except wizard.SetupError as error:
                self.events.put(("error", str(error)))
            except (Exception, SystemExit):
                # Do not expose raw Docker diagnostics, paths with credentials or subprocess input.
                self.events.put(("error", "Setup did not complete. Check Docker, bundle integrity, available disk and existing installations. No volumes were removed."))
        threading.Thread(target=work, daemon=False).start()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "progress":
                    self.status.set(value)
                    continue
                self.busy = False
                self.bar.stop()
                for control in self.controls:
                    control.configure(state="normal")
                self.mode_changed()
                if kind == "release":
                    self.select_release(value)
                elif kind == "maintenance":
                    self.status.set(value["message"])
                    if "url" in value:
                        self.result = value
                        self.launch.configure(state="normal")
                elif kind == "done":
                    self.result = value
                    self.launch.configure(state="normal")
                    if "password" in value:
                        self.status.set("Demo ready. Local sign-in: " + value["email"] + "\nPassword: " + value["password"])
                    elif value["recovery"]:
                        self.status.set("Live ready. Save this private recovery file securely: " + value["recovery"])
                    else:
                        self.status.set("Live ready. Existing account preserved.")
                else:
                    self.status.set(value)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def open_workspace(self):
        if self.result and self.result["url"] in wizard.URLS.values():
            webbrowser.open(self.result["url"])

    def close(self):
        if self.busy:
            self.status.set("Setup is running. Wait for it to finish before closing.")
        else:
            self.root.destroy()


def main():
    if sys.argv[1:] == ["--self-test"]:
        assert len(bundle.config_hashes()) == 3
        assert tk.Tcl().eval("info patchlevel")
        return
    if sys.argv[1:] == ["--ui-test"]:
        root = tk.Tk()
        App(root)
        root.update_idletasks()
        root.destroy()
        return
    try:
        initial, check_only = startup_release(sys.argv[1:], os.environ)
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        if "--release-check" in sys.argv[1:]:
            raise SystemExit("Release verification failed.")
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("AegisBridge setup", "Release verification failed. Use a trusted release and its separately obtained digest.", parent=root)
        root.destroy()
        raise SystemExit(1)
    if check_only:
        return
    root = tk.Tk()
    App(root, initial_release=initial)
    root.mainloop()


if __name__ == "__main__":
    main()


