"""Tests for tools/backup.py (loaded via importlib, like tests/tools/sync.py)."""
import contextlib
import importlib.util
import io
import os
import pathlib
import tempfile
import unittest

_PATH = pathlib.Path(__file__).parent.parent.parent / "tools" / "backup.py"
_spec = importlib.util.spec_from_file_location("backup", _PATH)
backup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backup)


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.card = os.path.join(self.tmp.name, "card")
        self.dest = os.path.join(self.tmp.name, "dest")
        _write(os.path.join(self.card, "Songs/wol/covers/A/A.m8s"), b"song-a")
        _write(os.path.join(self.card, "Songs/wol/covers/A/Samples/a.wav"), b"wav-a")
        _write(os.path.join(self.card, "Songs/wol/covers/A/Backup/A/A_1.m8s"), b"autosave")
        _write(os.path.join(self.card, "Songs/wol/covers/A/._A.m8s"), b"stub")
        _write(os.path.join(self.card, "Samples/Packs/wol/art/trk/00-KICK.wav"), b"kick")
        _write(os.path.join(self.card, "Samples/Packs/other/vendor.wav"), b"vendor")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args):
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                backup.main(["--card", self.card, "--dest", self.dest, *args])
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
                if isinstance(e.code, str):
                    out.write(e.code)
        return code, out.getvalue()

    def cur(self, rel):
        return os.path.join(self.dest, "current", rel)

    def test_dry_run_changes_nothing(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", out)
        self.assertFalse(os.path.exists(self.dest))

    def test_apply_mirrors_only_the_owned_folders(self):
        code, out = self.run_main("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("VERIFY     : OK", out)
        self.assertEqual(_read(self.cur("Songs/wol/covers/A/A.m8s")), b"song-a")
        self.assertTrue(os.path.exists(self.cur("Samples/Packs/wol/art/trk/00-KICK.wav")))
        self.assertFalse(os.path.exists(self.cur("Samples/Packs/other")))
        self.assertFalse(os.path.exists(self.cur("Songs/wol/covers/A/Backup")))
        self.assertFalse(os.path.exists(self.cur("Songs/wol/covers/A/._A.m8s")))
        self.assertEqual(len(os.listdir(os.path.join(self.dest, "snapshots"))), 1)

    def test_second_run_has_nothing_to_copy(self):
        self.run_main("--apply")
        code, out = self.run_main()
        self.assertIn("to copy    : 0", out)
        code, out = self.run_main("--apply")
        self.assertEqual(len(os.listdir(os.path.join(self.dest, "snapshots"))), 1)

    def test_scope_songs_leaves_packs_alone(self):
        code, _ = self.run_main("--apply", "--scope", "songs")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(self.cur("Songs/wol/covers/A/A.m8s")))
        self.assertFalse(os.path.exists(self.cur("Samples/Packs/wol")))

    def test_change_replaces_file_and_snapshot_keeps_the_old_one(self):
        self.run_main("--apply")
        _write(os.path.join(self.card, "Songs/wol/covers/A/A.m8s"), b"song-a-v2")
        self.run_main("--apply")
        self.assertEqual(_read(self.cur("Songs/wol/covers/A/A.m8s")), b"song-a-v2")
        snaps = sorted(os.listdir(os.path.join(self.dest, "snapshots")))
        self.assertEqual(len(snaps), 2)
        self.assertEqual(_read(os.path.join(self.dest, "snapshots", snaps[0], "Songs/wol/covers/A/A.m8s")), b"song-a")

    def test_vanished_files_move_to_removed(self):
        _write(os.path.join(self.card, "Songs/wol/covers/B/B.m8s"), b"b")
        for i in range(12):
            _write(os.path.join(self.card, "Songs/wol/covers/B/Samples/%d.wav" % i), b"w")
        self.run_main("--apply")
        os.remove(os.path.join(self.card, "Songs/wol/covers/B/B.m8s"))
        code, _ = self.run_main("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(_read(os.path.join(self.dest, "_removed", "Songs/wol/covers/B/B.m8s")), b"b")
        self.assertFalse(os.path.exists(self.cur("Songs/wol/covers/B/B.m8s")))

    def test_mass_removal_is_refused(self):
        for i in range(30):
            _write(os.path.join(self.card, "Songs/wol/covers/A/Samples/%d.wav" % i), b"w")
        self.run_main("--apply")
        for i in range(30):
            os.remove(os.path.join(self.card, "Songs/wol/covers/A/Samples/%d.wav" % i))
        code, out = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertIn("REFUSING", out)
        self.assertTrue(os.path.exists(self.cur("Songs/wol/covers/A/Samples/0.wav")))
        code, _ = self.run_main("--apply", "--allow-removals")
        self.assertEqual(code, 0)

    def test_missing_songs_folder_is_refused(self):
        import shutil
        shutil.rmtree(os.path.join(self.card, "Songs"))
        code, out = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertIn("REFUSING", out)

    def test_reference_outside_the_backup_set_is_warned(self):
        _write(os.path.join(self.card, "Songs/wol/covers/A/A.m8s"), b"..\x00/Samples/lalalai/stem.wav\x00..")
        _write(os.path.join(self.card, "Samples/lalalai/stem.wav"), b"stem")
        code, out = self.run_main()
        self.assertIn("NOT backed up", out)


if __name__ == "__main__":
    unittest.main()
