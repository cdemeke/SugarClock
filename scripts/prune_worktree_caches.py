"""Report ignored build caches in other SugarClock worktrees.

Stop builds before applying. Git cannot tell whether an unlocked checkout has
a running build. Keep personal files outside ignored build output directories.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

try:
    from scripts import patch_nimble
except ImportError:
    import patch_nimble


CACHES = (".pio/build", ".pio/libdeps", "ios/.build", "android/app/build",
          "android/.gradle", "tests/browser/node_modules")

NIMBLE_PATCHED_FILES = {
    patch_nimble.SOURCE: patch_nimble.PATCHED_SHA256,
    patch_nimble.SERVER_SOURCE: patch_nimble.SERVER_PATCHED_SHA256,
    patch_nimble.NPL_SOURCE: patch_nimble.NPL_PATCHED_SHA256,
}


def known_library_patches(directory):
    """Return expected post-install patches for pinned NimBLE-Arduino 2.5.0."""
    properties = directory / "library.properties"
    if properties.is_symlink() or not properties.is_file():
        return None
    values = dict(line.split("=", 1) for line in properties.read_text(errors="replace").splitlines()
                  if "=" in line and not line.lstrip().startswith("#"))
    if values.get("name") == "NimBLE-Arduino" and values.get("version") == "2.5.0":
        return directory, NIMBLE_PATCHED_FILES
    return None


def matches_known_patch(entry_path, info, allowed_patches):
    if allowed_patches is None or not stat.S_ISREG(info.st_mode):
        return False
    lib_root, expected_digests = allowed_patches
    try:
        relative = entry_path.relative_to(lib_root)
    except ValueError:
        return False
    expected = expected_digests.get(relative)
    if expected is None:
        return False
    fd = os.open(entry_path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(info, os.fstat(fd)):
            return False
        digest = hashlib.sha256()
        while chunk := os.read(fd, 65536):
            digest.update(chunk)
        return digest.hexdigest() == expected
    finally:
        os.close(fd)


def worktrees(porcelain):
    """Parse Git's -z format so spaces, newlines and quotes stay literal."""
    for entry in porcelain.split("\0\0"):
        fields = entry.split("\0")
        if not fields[0].startswith("worktree "):
            continue
        if any(field.partition(" ")[0] in {"bare", "locked", "prunable"} for field in fields):
            continue
        branch = next((f.removeprefix("branch refs/heads/") for f in fields
                       if f.startswith("branch refs/heads/")), "detached")
        yield Path(fields[0][len("worktree "):]), branch


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], stderr=subprocess.PIPE)


def expected_file(relative, parts, name):
    # Loose files in an ignored directory may still be user data.
    if relative == ".pio/build":
        return name.endswith((".a", ".bin", ".checksum", ".d", ".dblite", ".elf", ".map", ".o", ".su"))
    if relative == ".pio/libdeps":
        return len(parts) >= 2 or (len(parts) == 1 and name == "integrity.dat")
    if relative == "tests/browser/node_modules":
        return bool(parts) or name == ".package-lock.json"
    if relative == "android/.gradle":
        return name.endswith((".bin", ".lock", ".properties", ".probe"))
    if relative == "android/app/build":
        return bool(parts) and parts[0] in {"generated", "intermediates", "kotlin", "kotlinToolingMetadata",
                                     "outputs", "reports", "test-results", "tmp"}
    if relative == "ios/.build":
        if parts:
            return parts[0] in {"artifacts", "out", "debug", "release"} or "-apple-" in parts[0]
        return name in {".lock", "CACHEDIR.TAG", "manifest.pif", "workspace-state.json",
                        "build.db", "debug.yaml", "release.yaml", ".buildSystem_debug", ".buildSystem_release"}
    return False


def scan_cache(root, relative):
    """Return None for anything except a self-contained, ignored cache."""
    path = root / relative
    if relative not in CACHES or not path.is_dir() or path.resolve(strict=True) != path:
        return None
    # Check each checkout's own index and ignore rules. Even an ignored
    # directory can contain force-added files or explicitly unignored paths.
    if not git(root, "check-ignore", "--", relative + "/"):
        return None
    if git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", relative):
        return None

    size = 0
    device = root.stat().st_dev
    snapshot = {}
    pending = [(path, None, None)]
    while pending:
        directory, installed, allowed_patches = pending.pop()
        parts = directory.relative_to(path).parts
        # Preserve dependency trees with missing install metadata or later edits.
        if relative == ".pio/libdeps" and len(parts) == 2:
            installed = (directory / ".piopm").stat().st_mtime_ns
            allowed_patches = known_library_patches(directory)
        if relative == "tests/browser/node_modules" and not parts:
            installed = (path / ".package-lock.json").stat().st_mtime_ns
        parent = directory.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_dev != device:
            return None
        files = {}
        snapshot[directory] = (parent, files)
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.casefold() in {".hil-local", ".git"}:
                    return None
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append((Path(entry.path), installed, allowed_patches))
                    continue
                if installed is not None and info.st_mtime_ns > installed:
                    if not matches_known_patch(Path(entry.path), info, allowed_patches):
                        return None
                if stat.S_ISREG(info.st_mode):
                    if not expected_file(relative, parts, entry.name):
                        return None
                    size += info.st_size
                elif stat.S_ISLNK(info.st_mode):
                    if not Path(entry.path).resolve().is_relative_to(path):
                        return None
                else:
                    return None
                files[entry.name] = info
    return size, snapshot


def remove_snapshot(snapshot):
    # Unlink only inspected entries, never a tree that might have changed
    # during the scan. New files keep their containing directory non-empty.
    for directory, (parent, files) in reversed(snapshot.items()):
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(parent, os.fstat(fd)):
                raise RuntimeError("Cache directory changed during cleanup")
            for name, info in files.items():
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not os.path.samestat(info, current) or info.st_mtime_ns != current.st_mtime_ns:
                    raise RuntimeError("Cache file changed during cleanup")
                os.unlink(name, dir_fd=fd)
        finally:
            os.close(fd)
        directory.rmdir()


def collect(current, porcelain, *, include_current=False, apply=False):
    rows = []
    current = current.resolve()
    cwd = Path.cwd()
    for root, branch in worktrees(porcelain):
        if not root.is_absolute() or root.is_symlink() or not (root / ".git").exists():
            continue
        root = root.resolve()
        if any(part.casefold() in {".hil-local", ".git"} for part in root.parts):
            continue
        if not include_current and (root == current or cwd.is_relative_to(root)):
            continue
        caches = {}
        for relative in CACHES:
            try:
                scan = scan_cache(root, relative)
            except (OSError, RuntimeError, subprocess.CalledProcessError):
                # Missing/unreadable files, link loops and Git failures fail closed.
                continue
            if scan is None:
                continue
            size, snapshot = scan
            if apply:
                remove_snapshot(snapshot)
            caches[relative] = size
        if caches:
            rows.append({"worktree": root.name, "branch": branch,
                         "caches": caches, "bytes": sum(caches.values())})
    return {"applied": apply, "worktrees": rows, "total_bytes": sum(row["bytes"] for row in rows)}


def human_size(size):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--apply", action="store_true", help="delete the listed caches")
    parser.add_argument("--include-current", action="store_true", help="also scan this worktree")
    parser.add_argument("--json", action="store_true", help="report exact sizes in bytes")
    args = parser.parse_args(argv)
    current = Path(__file__).resolve().parents[1]
    porcelain = os.fsdecode(git(current, "worktree", "list", "--porcelain", "-z"))
    report = collect(current, porcelain, include_current=args.include_current, apply=args.apply)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print("Removed build caches" if args.apply else "Dry run — stop builds before using --apply")
    rows = report["worktrees"]
    width = max([len("Worktree")] + [len(row["worktree"]) for row in rows])
    print(f"{'Worktree':<{width}}  {'Size':>12}  Caches (branch)")
    for row in rows:
        print(f"{row['worktree']:<{width}}  {human_size(row['bytes']):>12}  "
              f"{', '.join(row['caches'])} ({row['branch']})")
    print(f"{'Total':<{width}}  {human_size(report['total_bytes']):>12}")


if __name__ == "__main__":
    main()
