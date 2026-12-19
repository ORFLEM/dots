"""Install dotfiles without replacing files, or prepare a local NixOS snapshot."""

import argparse
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import tomllib


REPO = Path(__file__).resolve().parent
BASH_FILES = (Path(".bashrc"), Path(".bash_profile"))
LOCKSCREEN = Path(".config/JES/lock-preview.toml")
QT_CONFIG = Path(".config/qt6ct/qt6ct.conf")
PLUGINS = Path(".config/JES/plugins")
EXCLUDED = {".git", ".ssh", "secrets", "credentials", "private-keys", "cache",
            ".cache", "__pycache__", ".env", "id_ed25519", "id_rsa"}


def exists(path):
    return path.exists() or path.is_symlink()


def files(root, prefix):
    start = root / prefix
    if start.is_symlink() or not start.is_dir():
        raise ValueError(f"Missing ordinary directory: {start}")
    for parent, directories, filenames in os.walk(start, followlinks=False):
        base = Path(parent)
        directories[:] = sorted(n for n in directories if n.casefold() not in EXCLUDED
                                and not (base / n).is_symlink())
        for name in sorted(filenames):
            path = base / name
            if (name.casefold() in EXCLUDED or name.startswith(".env.")
                    or path.suffix.lower() in {".bak", ".pyc", ".pem", ".key"}
                    or path.is_symlink() or not path.is_file()):
                continue
            yield path.relative_to(root)


def ensure_parent(root, relative):
    parent = root
    for part in relative.parent.parts:
        parent = parent / part
        try:
            parent.mkdir()
        except FileExistsError:
            if parent.is_symlink() or not parent.is_dir():
                return False
    return True


def install(root, relative, source=None, payload=None):
    target = root / relative
    if not ensure_parent(root, relative) or exists(target):
        print(f"Skipped existing file or parent: {target}")
        return
    try:
        if source is not None:
            with source.open("rb") as stream, target.open("xb") as out:
                os.fchmod(out.fileno(), 0o755 if source.stat().st_mode & stat.S_IXUSR else 0o644)
                shutil.copyfileobj(stream, out)
        else:
            with target.open("xb") as out:
                out.write(payload)
    except FileExistsError:
        print(f"Skipped existing file: {target}")
    else:
        print(f"Installed {target}")


def install_home(home, jes_only):
    paths = list(files(REPO, Path(".config/JES" if jes_only else ".config")))
    if not jes_only:
        for path in BASH_FILES:
            source = REPO / path
            if source.is_file() and not source.is_symlink():
                paths.append(path)
    media_path = None
    lock = None
    if LOCKSCREEN in paths:
        raw = (REPO / LOCKSCREEN).read_text(encoding="utf-8")
        background = tomllib.loads(raw).get("background", "")
        if not background:
            lock = raw
        else:
            media = Path(background.removeprefix("~/.config/JES/"))
            media_path = LOCKSCREEN.parent / media
            if not media.is_absolute() and ".." not in media.parts and media_path in paths:
                lock, count = re.subn(
                    r"^\s*background\s*=.*$",  # TOML stores a single-line path
                    lambda _: "background = " + json.dumps(str(home / media_path), ensure_ascii=False),
                    raw, flags=re.M,
                )
                if count != 1:
                    lock = None
            if lock is None:
                print("Skipped lockscreen config: its configured background is not in this snapshot")

    # Do not mix the snapshot with a different installed revision of a plugin.
    installed_plugins = {
        p.parts[len(PLUGINS.parts)]
        for p in paths if p.is_relative_to(PLUGINS) and len(p.parts) > len(PLUGINS.parts) + 1
        and exists(home / PLUGINS / p.parts[len(PLUGINS.parts)])
    } if not any((home / path).is_symlink() for path in (Path(".config"), PLUGINS.parent, PLUGINS)) else set()

    for path in sorted(paths, key=lambda p: (p == LOCKSCREEN, p)):
        if path.is_relative_to(PLUGINS) and path.parts[len(PLUGINS.parts)] in installed_plugins:
            print(f"Skipped existing plugin: {path}")
            continue
        if path == LOCKSCREEN:
            if lock is None:
                continue
            if media_path is not None and not (home / media_path).is_file():
                print("Skipped lockscreen config: the background was not installed")
                continue
            install(home, path, payload=lock.encode("utf-8"))
        elif path == QT_CONFIG:
            qt = (REPO / path).read_text(encoding="utf-8")
            qt = qt.replace("/home/orflem/.config/", str(home / ".config") + "/")
            install(home, path, payload=qt.encode("utf-8"))
        else:
            install(home, path, source=REPO / path)


def detect_nixos_fields():
    hostname = socket.gethostname().split(".", 1)[0]
    account = pwd.getpwuid(os.getuid())
    username = account.pw_name
    declared = {}
    installed_config = Path("/etc/nixos/user-config.toml")
    try:
        if not installed_config.is_symlink() and installed_config.is_file() and installed_config.stat().st_size <= 16_384:
            source = tomllib.loads(installed_config.read_text(encoding="utf-8"))
            if source.get("hostname") == hostname and source.get("username") == username:
                declared = source
    except (OSError, ValueError):
        pass

    timezone = ""
    localtime = Path("/etc/localtime")
    try:
        path = localtime.resolve(strict=True).as_posix()
        if "/zoneinfo/" in path:
            timezone = path.split("/zoneinfo/", 1)[1]
    except OSError:
        pass
    if not timezone:
        try:
            candidate = Path("/etc/timezone").read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", candidate):
                timezone = candidate
        except (OSError, UnicodeError):
            pass

    sessions = {
        "driftwm": "driftwm-session", "driftwm-session": "driftwm-session",
        "sway": "sway", "swayfx": "sway", "zwwm": "zwwm", "niri": "niri-session",
        "niri-session": "niri-session", "hyprland": "Hyprland",
    }
    active = next((sessions[entry.lower()] for var in
                   ("XDG_SESSION_DESKTOP", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION")
                   for entry in os.environ.get(var, "").split(":")
                   if entry.lower() in sessions), None)
    return {
        "hostname": hostname,
        "username": username,
        "description": declared.get("description") or account.pw_gecos.split(",", 1)[0].strip() or username,
        "timezone": timezone or declared.get("timezone") or "UTC",
        "preferred_WM": declared.get("preferred_WM") or declared.get("prefered_WM") or active or "driftwm-session",
    }


def prepare_nixos(home, args):
    root = Path(os.path.abspath(args.prepare_nixos.expanduser()))
    if root == home or not root.is_relative_to(home) or root.is_relative_to(REPO) or REPO.is_relative_to(root):
        raise ValueError("Choose a separate NixOS output directory inside your home")
    fields = detect_nixos_fields()
    previous_user = fields["username"]
    fields.update(
        (key, value) for key, value in {
            "hostname": args.hostname, "username": args.username,
            "description": args.description, "timezone": args.timezone,
            "preferred_WM": args.wm,
        }.items() if value is not None
    )
    if args.description is None and fields["username"] != previous_user:
        fields["description"] = fields["username"]
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", fields["hostname"]):
        raise ValueError("Provide a valid --hostname")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", fields["username"]):
        raise ValueError("Provide a valid --username")
    if not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", fields["timezone"]):
        raise ValueError("Provide a valid --timezone, e.g. Asia/Tomsk")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", fields["preferred_WM"]):
        raise ValueError("Provide a --wm session command without arguments")
    if any(ord(c) < 32 or ord(c) == 127 for c in fields["description"]):
        raise ValueError("--description cannot contain control characters")

    src = REPO / "NixOS"
    required = tuple(map(Path, ("flake.nix", "configuration.nix", "browser-spectralium.nix")))
    for path in required:
        if (src / path).is_symlink() or not (src / path).is_file():
            raise ValueError(f"Missing regular NixOS snapshot file: {path}")
    extra = [path for folder in ("modules", "patches") for path in files(src, Path(folder))]
    lockfile = Path("flake.lock")
    if (src / lockfile).is_file() and not (src / lockfile).is_symlink():
        extra.append(lockfile)

    root_rel = root.relative_to(home)
    if not ensure_parent(home, root_rel / "user-config.toml"):
        raise ValueError("NixOS output has a symbolic link or non-directory parent")
    text = "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in fields.items())
    install(root, Path("user-config.toml"), payload=text.encode("utf-8"))
    for path in (*required, *extra):
        install(root, path, source=src / path)
    if not (root / lockfile).is_file():
        print(f"No flake.lock in the snapshot; run nix flake lock in {root} when ready.")
    print("Review configuration.nix and add your hardware-configuration.nix before using this flake.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--jes-only", action="store_true", help="install only JES")
    modes.add_argument("--prepare-nixos", type=Path, metavar="DIR", help="copy the flake and generate user-config.toml without applying it")
    modes.add_argument("--bash", action="store_true", help=argparse.SUPPRESS)  # legacy spelling; full install now includes Bash
    parser.add_argument("--hostname")
    parser.add_argument("--username")
    parser.add_argument("--description")
    parser.add_argument("--timezone")
    parser.add_argument("--wm", "--preferred-wm")
    args = parser.parse_args()
    home = Path.home().resolve()
    try:
        if not home.is_dir():
            raise ValueError("The home directory does not exist")
        if args.prepare_nixos:
            prepare_nixos(home, args)
        elif any(v is not None for v in (args.hostname, args.username, args.description, args.timezone, args.wm)):
            parser.error("NixOS user options require --prepare-nixos")
        else:
            install_home(home, args.jes_only)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
