"""Tests for tools/songs.py (loaded via importlib, like tests/tools/sync.py)."""
import contextlib
import importlib.util
import io
import os
import pathlib
import tempfile
import unittest

from m8.api.project import M8Project
from tests.conventions.fixtures import untidy_song

_PATH = pathlib.Path(__file__).parent.parent.parent / "tools" / "songs.py"
_spec = importlib.util.spec_from_file_location("songs", _PATH)
songs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(songs)


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = songs.main(list(args))
    return code, out.getvalue()


class TestMove(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.card = os.path.join(self.tmp.name, "card")
        self.dest = os.path.join(self.tmp.name, "dest")
        for base in (self.card, os.path.join(self.dest, "current")):
            _write(os.path.join(base, "Songs/wol/sketches/FOO/FOO.m8s"), b"foo")
            _write(os.path.join(base, "Songs/wol/sketches/FOO/Samples/f.wav"), b"wav")
        os.makedirs(os.path.join(self.card, "Songs/wol/covers"))

    def tearDown(self):
        self.tmp.cleanup()

    def move(self, *extra, names=("FOO",)):
        return _run("move", "--card", self.card, "--dest", self.dest, "--from", "sketches", "--to", "covers", *extra, *names)

    def test_dry_run_moves_nothing(self):
        code, out = self.move()
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", out)
        self.assertTrue(os.path.isdir(os.path.join(self.card, "Songs/wol/sketches/FOO")))

    def test_apply_moves_card_and_mirror(self):
        code, out = self.move("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("CHECKSUMS IDENTICAL", out)
        for base in (self.card, os.path.join(self.dest, "current")):
            self.assertEqual(_read(os.path.join(base, "Songs/wol/covers/FOO/FOO.m8s")), b"foo")
            self.assertFalse(os.path.exists(os.path.join(base, "Songs/wol/sketches/FOO")))

    def test_name_in_another_category_is_refused(self):
        _write(os.path.join(self.card, "Songs/wol/mashups/foo/foo.m8s"))
        code, out = self.move("--apply")
        self.assertEqual(code, 1)
        self.assertIn("already exists in mashups", out)
        self.assertTrue(os.path.isdir(os.path.join(self.card, "Songs/wol/sketches/FOO")))

    def test_missing_source_is_refused(self):
        code, out = self.move(names=("NOPE",))
        self.assertEqual(code, 1)
        self.assertIn("missing source", out)

    def test_same_category_is_refused(self):
        code, out = _run("move", "--card", self.card, "--dest", self.dest, "--from", "covers", "--to", "covers", "FOO")
        self.assertEqual(code, 1)


class TestBundle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.card = os.path.join(self.tmp.name, "card")
        self.root = os.path.join(self.card, "work", "etudes")
        os.makedirs(os.path.join(self.card, "Samples"))
        self.song = os.path.join(self.root, "VERSE1.m8s")
        os.makedirs(self.root)
        project = untidy_song()
        project.write_to_file(self.song)
        self.paths = {}
        for i, ins in enumerate(project.instruments):
            p = getattr(ins, "sample_path", None)
            p = p.strip() if p else ""
            if p:
                absp = p if p.startswith("/") else "/" + p
                _write(os.path.join(self.card, absp.lstrip("/")), b"RIFF" + bytes([i]) * 16)
                self.paths[i] = absp

    def tearDown(self):
        self.tmp.cleanup()

    def bundle(self, *extra):
        return _run("bundle", "--card", self.card, "--root", self.root, *extra)

    def test_fixture_has_a_sample(self):
        self.assertTrue(self.paths)

    def test_dry_run_changes_nothing(self):
        before = _read(self.song)
        code, out = self.bundle()
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", out)
        self.assertEqual(_read(self.song), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, "VERSE1")))

    def test_apply_builds_the_bundle(self):
        before = _read(self.song)
        code, out = self.bundle("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("OK      VERSE1", out)
        bundle = os.path.join(self.root, "VERSE1")
        self.assertFalse(os.path.exists(self.song))
        project = M8Project.read_from_file(os.path.join(bundle, "VERSE1.m8s"))
        for i, absp in self.paths.items():
            rel = project.instruments[i].sample_path.strip()
            self.assertEqual(rel, "Samples/" + os.path.basename(absp))
            self.assertEqual(_read(os.path.join(bundle, rel)), _read(os.path.join(self.card, absp.lstrip("/"))))
        backups = os.listdir(os.path.join(bundle, "Backup", "VERSE1"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(_read(os.path.join(bundle, "Backup", "VERSE1", backups[0])), before)

    def test_missing_sample_skips_the_project(self):
        os.remove(os.path.join(self.card, next(iter(self.paths.values())).lstrip("/")))
        code, out = self.bundle("--apply")
        self.assertIn("SKIP (missing samples)", out)
        self.assertTrue(os.path.exists(self.song))
        self.assertFalse(os.path.exists(os.path.join(self.root, "VERSE1")))

    def test_unknown_only_name_is_refused(self):
        code, out = self.bundle("--only", "NOPE")
        self.assertEqual(code, 1)
        self.assertIn("REFUSING", out)


if __name__ == "__main__":
    unittest.main()
