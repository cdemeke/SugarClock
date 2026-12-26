"""Prepare only the fresh PlatformIO LittleFS image. Never filter backups."""
import atexit
from pathlib import Path
import shutil
import tempfile


def copy_overlays(source, destination, embedded, relative=Path()):
    for path in source.iterdir():
        key = relative / path.name
        target = destination / key
        if path.is_dir():
            if path.is_symlink():
                raise ValueError(f"Cannot safely stage linked directory {path}")
            copy_overlays(path, destination, embedded, key)
        else:
            original = embedded.get(key.as_posix())
            if original is not None and path.read_bytes() == original:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


def stage_filesystem(env, embedded):
    # SCons runs mklittlefs after this script returns. Keep the private staging
    # directory alive until then, including when it contains no files.
    stage = tempfile.TemporaryDirectory(prefix="sugarclock-fs-")
    atexit.register(stage.cleanup)
    copy_overlays(Path(env.subst("$PROJECT_DATA_DIR")), Path(stage.name), embedded)
    env.Replace(PROJECT_DATA_DIR=stage.name)
