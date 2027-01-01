import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts import prune_worktree_caches as prune


class WorktreeCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.current = Path(temp.name).resolve() / "current"
        self.other = self.current.parent / "other checkout"
        for root in (self.current, self.other):
            root.mkdir()
            prune.git(root, "init", "-q")
            (root / ".gitignore").write_text("".join(f"/{cache}/\n" for cache in prune.CACHES))
        self.listing = (f"worktree {self.current}\0branch refs/heads/main\0\0"
                        f"worktree {self.other}\0detached\0\0")

    def write(self, relative, data=b"abc"):
        path = self.other / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_porcelain_keeps_literal_names_and_skips_unavailable_worktrees(self):
        listing = (self.listing + "worktree /a\nb\0branch refs/heads/topic\0\0"
                   "worktree /locked\0locked in use\0\0worktree /gone\0prunable missing\0\0"
                   "worktree /shared\0bare\0\0")
        self.assertEqual(list(prune.worktrees(listing)),
                         [(self.current, "main"), (self.other, "detached"), (Path("/a\nb"), "topic")])

    def test_dry_run_totals_and_current_opt_in(self):
        for output in (".pio/build/esp32dev/main.o", ".pio/libdeps/esp32dev/integrity.dat",
                       "ios/.build/manifest.pif", "android/app/build/outputs/app.apk",
                       "android/.gradle/file-system.probe", "tests/browser/node_modules/.package-lock.json"):
            self.write(output)
        current = self.current / ".pio/build/main.o"
        current.parent.mkdir(parents=True)
        current.write_bytes(b"abcd")
        report = prune.collect(self.current, self.listing)
        self.assertFalse(report["applied"])
        self.assertEqual(report["total_bytes"], 18)
        self.assertEqual(len(report["worktrees"]), 1)
        self.assertEqual(report["worktrees"][0]["caches"], dict.fromkeys(prune.CACHES, 3))
        report = prune.collect(self.current, self.listing, include_current=True)
        self.assertEqual(report["total_bytes"], 22)
        self.assertTrue(current.exists())

    def test_cli_json_and_table_default_to_dry_run(self):
        file = self.write(".pio/build/firmware.bin")
        original = prune.git

        def fixture_git(root, *args):
            if args[0] == "worktree":
                return self.listing.encode()
            return original(root, *args)

        with mock.patch.object(prune, "git", side_effect=fixture_git):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                prune.main(["--json"])
            report = json.loads(output.getvalue())
            self.assertEqual(report["total_bytes"], 3)
            self.assertFalse(report["applied"])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                prune.main([])
            self.assertIn("Dry run", output.getvalue())
            self.assertIn("Total", output.getvalue())
        self.assertTrue(file.exists())

    def test_only_removes_reviewed_cache_in_temporary_checkout(self):
        artifact = self.write(".pio/build/esp32dev/main.o")
        keep = [self.write(name) for name in (".hil-local/capture", ".pio/tls-source/archive",
                                             "src/main.cpp", "my notes", ".pio/other/user.txt")]
        report = prune.collect(self.current, self.listing, apply=True)
        self.assertEqual(report["total_bytes"], 3)
        self.assertFalse(artifact.exists())
        self.assertFalse((self.other / ".pio/build").exists())
        self.assertTrue((self.other / ".git").is_dir())
        for path in keep:
            self.assertEqual(path.read_bytes(), b"abc")

    def test_protects_tracked_unignored_and_unexpected_files(self):
        tracked = self.write(".pio/build/main.o")
        prune.git(self.other, "add", "-f", "--", ".pio/build/main.o")
        untracked = self.write("ios/.build/manifest.pif")
        (self.other / ".gitignore").write_text("/.pio/build/\n/android/app/build/\n")
        notes = self.write("android/app/build/notes.txt")
        report = prune.collect(self.current, self.listing, apply=True)
        self.assertEqual(report["total_bytes"], 0)
        for path in (tracked, untracked, notes):
            self.assertTrue(path.exists())

    def test_protected_subtrees_and_symlinks_are_skipped(self):
        protected = [self.write("ios/.build/checkouts/pkg/.git/HEAD"),
                     self.write(".pio/libdeps/esp32dev/.hil-local/data"),
                     self.write(".hil-local/build/main.o"), self.write("src/main.o")]
        (self.other / ".pio/build").symlink_to(self.other / "src")
        (self.other / "android").mkdir()
        (self.other / "android/app").symlink_to(self.other / ".hil-local")
        (self.other / "android/.gradle").mkdir()
        (self.other / "android/.gradle/link").symlink_to(self.current)
        report = prune.collect(self.current, self.listing, apply=True)
        self.assertEqual(report["worktrees"], [])
        for path in protected:
            self.assertTrue(path.exists())

    def test_modified_dependencies_are_preserved(self):
        marker = self.write(".pio/libdeps/esp32dev/library/.piopm")
        os.utime(marker, (1, 1))
        edited = self.write(".pio/libdeps/esp32dev/library/src/file.cpp")
        loose = self.write("tests/browser/node_modules/package/notes.txt")
        report = prune.collect(self.current, self.listing, apply=True)
        self.assertEqual(report["worktrees"], [])
        self.assertTrue(edited.exists())
        self.assertTrue(loose.exists())

    def test_known_nimble_build_patches_are_cleaned_while_personal_edits_stay_protected(self):
        from scripts import patch_nimble
        # Build a realistic .pio/libdeps/esp32dev/NimBLE-Arduino layout with
        # patched files newer than .piopm (matching a real PlatformIO build).
        lib = ".pio/libdeps/esp32dev/NimBLE-Arduino"
        marker = self.write(f"{lib}/.piopm", b"{}")
        props = self.write(f"{lib}/library.properties", b"name=NimBLE-Arduino\nversion=2.5.0\n")
        os.utime(marker, (1, 1))
        os.utime(props, (1, 1))

        patched_paths = []
        # Populate the three known patched paths with exact expected digests.
        # Use patch_nimble's pinned digests via mocked sha256 or real synthetic content
        # matching the patched SHA-256 constants.
        samples = {
            patch_nimble.SOURCE: b"patched host source\n",
            patch_nimble.SERVER_SOURCE: b"patched server source\n",
            patch_nimble.NPL_SOURCE: b"patched npl source\n",
        }
        expected_map = {
            rel: prune.hashlib.sha256(data).hexdigest()
            for rel, data in samples.items()
        }
        for rel, data in samples.items():
            p = self.write(f"{lib}/{rel.as_posix()}", data)
            os.utime(p, (10, 10))
            patched_paths.append(p)

        with mock.patch.dict(prune.NIMBLE_PATCHED_FILES, expected_map, clear=True):
            # Tampering with even one byte of a patched file must still protect .pio/libdeps.
            tampered = patched_paths[0]
            tampered.write_bytes(samples[patch_nimble.SOURCE] + b"// personal edit\n")
            os.utime(tampered, (10, 10))
            report = prune.collect(self.current, self.listing, apply=True)
            self.assertEqual(report["worktrees"], [])
            self.assertTrue(tampered.exists())

            # Restoring the exact known patched content allows cleanup to succeed.
            tampered.write_bytes(samples[patch_nimble.SOURCE])
            os.utime(tampered, (10, 10))
            report = prune.collect(self.current, self.listing, apply=True)
            self.assertEqual(len(report["worktrees"]), 1)
            self.assertIn(".pio/libdeps", report["worktrees"][0]["caches"])
            self.assertFalse((self.other / ".pio/libdeps").exists())

    def test_files_added_after_scan_are_never_removed(self):
        self.write(".pio/build/main.o")
        _, snapshot = prune.scan_cache(self.other, ".pio/build")
        late = self.write(".pio/build/late.o")
        with self.assertRaises(OSError):
            prune.remove_snapshot(snapshot)
        self.assertTrue(late.exists())


if __name__ == "__main__":
    unittest.main()
