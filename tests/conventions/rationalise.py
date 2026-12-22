import contextlib
import io
import os
import tempfile
import unittest

from m8.api.fx import M8FXTuple, M8SequenceFX
from m8.api.modulator import M8LFOModulator, M8TrigModulator
from m8.api.playback import song_playback
from m8.api.project import M8Project
from m8.conventions import layout, rationalise as R
from m8.conventions.analyse import analyse
from tests.conventions.fixtures import untidy_song

PATHS = {5: "Samples/snare.wav"}


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _checks_pass(old, new):
    failed = [m for ok, m in R.verify(old, M8Project.read(bytes(new.write()))) if not ok]
    return failed


class TestRationalise(unittest.TestCase):
    def setUp(self):
        self.old = untidy_song()
        self.new, self.notes = R.rationalise(self.old, path_fixes=PATHS)

    def test_every_check_passes(self):
        self.assertEqual(_checks_pass(self.old, self.new), [])

    def test_input_is_not_modified(self):
        self.assertEqual(bytes(self.old.write()), bytes(untidy_song().write()))

    def test_orphans_cleared_and_duplicates_merged(self):
        new = self.new
        self.assertTrue(new.chains[0xC8].is_empty() and new.phrases[0xC9].is_empty() and new.phrases[0x07].is_empty())
        self.assertEqual(layout.duplicates(new), ([], []))
        self.assertEqual([s.phrase for s in new.chains[0x10]][:2], [0x10, 0x10])    # both steps use the one phrase

    def test_numbered_10_20_30_by_track(self):
        new = self.new
        self.assertEqual([new.song[0][c] for c in (0, 1, 3)], [0x10, 0x20, 0x40])
        self.assertEqual(new.song[2][0], 0x10)
        self.assertFalse(new.phrases[0x20].is_empty() or new.phrases[0x40].is_empty())

    def test_instruments_active_gap_parked(self):
        new = self.new
        self.assertEqual([new.instruments[i].name.strip() for i in (0, 1, 2, 4)], ["KICK", "SNARE", "BASS", "SPARE"])
        self.assertFalse(new.instruments.is_concrete(3))
        self.assertTrue(layout.instrument_layout(new).conformant)
        self.assertEqual([i for i in layout.concrete_instruments(new)], [0, 1, 2, 4])

    def test_each_instrument_owns_its_eq_and_no_eq_gets_the_default(self):
        new = self.new
        self.assertEqual(layout.eq_ownership_problems(new), [])
        self.assertEqual(bytes(new.eqs[1].write()), bytes(R.default_eq_of(self.old).write()))

    def test_modulators_compacted(self):
        bass = self.new.instruments[2]
        self.assertIsInstance(bass.modulators[2], M8LFOModulator)
        self.assertEqual(bass.modulators[2].destination, 1)
        self.assertEqual(layout.modulator_problems(bass, layout.default_modulators(self.new)), [])

    def test_paths_made_relative(self):
        self.assertEqual(self.new.instruments[1].sample_path.strip(), "Samples/snare.wav")

    def test_playback_is_unchanged(self):
        key = R.identity_key_for(bytes(R.default_eq_of(self.old).write()))
        self.assertEqual(song_playback(self.old, instrument_key=key), song_playback(self.new, instrument_key=key))

    def test_second_run_changes_nothing(self):
        again, _ = R.rationalise(self.new)
        self.assertEqual(bytes(again.write()), bytes(self.new.write()))

    def test_a_corrupted_result_fails_verification(self):
        self.new.phrases[0x10][0].note = 0x50
        self.assertTrue(any("playback" in m for m in _checks_pass(self.old, self.new)))


class TestTables(unittest.TestCase):
    def test_instrument_tables_follow_and_free_table_ff_is_left_alone(self):
        p = untidy_song()
        p.tables[9][0].transpose = 0x05               # BASS's own table
        p.tables[0xFF][0].transpose = 0x0C            # a free table, reached by TBX FF
        p.phrases[0x34][1].fx[0] = M8FXTuple(key=M8SequenceFX.TBX, value=0xFF)
        new, _ = R.rationalise(p, path_fixes=PATHS)
        self.assertEqual(_checks_pass(p, new), [])
        self.assertEqual(new.tables[2][0].transpose, 0x05)    # BASS is now instrument 2
        self.assertTrue(new.tables[9].is_empty())
        self.assertEqual(new.tables[0xFF][0].transpose, 0x0C)


class TestRefusals(unittest.TestCase):
    def test_order_must_list_each_instrument_once(self):
        with self.assertRaises(R.Refusal):
            R.rationalise(untidy_song(), order=[3, 5, "x", 20])

    def test_order_must_put_active_before_the_gap(self):
        with self.assertRaises(R.Refusal):
            R.rationalise(untidy_song(), order=[3, 5, "x", 9, 20])

    def test_explicit_order_is_honoured(self):
        new, _ = R.rationalise(untidy_song(), order=[9, 3, 5, "x", 20])
        self.assertEqual([new.instruments[i].name.strip() for i in (0, 1, 2, 4)], ["BASS", "KICK", "SNARE", "SPARE"])

    def test_dangling_trig_modulator_that_would_become_live_is_refused(self):
        p = untidy_song()
        trig = M8TrigModulator()
        trig.destination = 1
        trig.src = 1                                   # empty slot 1 is about to hold an instrument
        p.instruments[9].modulators[0] = trig
        with self.assertRaises(R.Refusal):
            R.rationalise(p, path_fixes=PATHS)

    def test_trig_modulator_follows_its_instrument(self):
        p = untidy_song()
        trig = M8TrigModulator()
        trig.destination = 1
        trig.src = 5
        p.instruments[9].modulators[0] = trig
        new, _ = R.rationalise(p, path_fixes=PATHS)
        self.assertEqual(_checks_pass(p, new), [])
        self.assertTrue(any(isinstance(m, M8TrigModulator) and m.src == 1 for m in new.instruments[2].modulators))


class TestSchemeAndVoices(unittest.TestCase):
    def test_scheme_00_numbers_from_zero(self):
        old = untidy_song()
        new, _ = R.rationalise(old, path_fixes=PATHS, base=0x00)
        self.assertEqual([new.song[0][c] for c in (0, 1, 3)], [0x00, 0x10, 0x30])
        self.assertEqual(R.verify(old, M8Project.read(bytes(new.write())), base=0x00) and
                         [m for ok, m in R.verify(old, M8Project.read(bytes(new.write())), base=0x00) if not ok], [])

    def test_voices_swap_moves_columns_and_volumes(self):
        old = untidy_song()
        old.mixer.track_volumes = [0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80]
        voices = [4, 2, 3, 1, 7, 6, 5, 8]
        new, notes = R.rationalise(old, path_fixes=PATHS, voices=voices)
        failed = [m for ok, m in R.verify(old, M8Project.read(bytes(new.write())), voices=voices) if not ok]
        self.assertEqual(failed, [])
        self.assertEqual(list(new.mixer.track_volumes), [0x40, 0x20, 0x30, 0x10, 0x70, 0x60, 0x50, 0x80])
        self.assertTrue(any("voices rearranged" in n for n in notes))
        for row in range(len(old.song)):
            self.assertEqual(old.song[row][3] == 255, new.song[row][0] == 255)
            self.assertEqual(old.song[row][0] == 255, new.song[row][3] == 255)

    def test_voices_must_be_a_permutation(self):
        with self.assertRaises(R.Refusal):
            R.rationalise(untidy_song(), voices=[1, 1, 3, 4, 5, 6, 7, 8])

    def test_verify_catches_a_voice_swap_that_was_not_declared(self):
        old = untidy_song()
        new, _ = R.rationalise(old, path_fixes=PATHS, voices=[4, 2, 3, 1, 5, 6, 7, 8])
        failed = [m for ok, m in R.verify(old, M8Project.read(bytes(new.write()))) if not ok]
        self.assertTrue(failed)


class TestTransposeFlag(unittest.TestCase):
    def test_switched_off_only_on_request(self):
        p = untidy_song()
        p.instruments[3].transpose = 1
        kept, _ = R.rationalise(p, path_fixes=PATHS)
        self.assertEqual(kept.instruments[0].transpose, 1)
        fixed, _ = R.rationalise(p, path_fixes=PATHS, fix_transpose=True)
        self.assertEqual(fixed.instruments[0].transpose, 0)


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.card = os.path.join(self.tmp.name, "card")
        self.bundle = os.path.join(self.card, "Songs", "wol", "covers", "DEMO")
        os.makedirs(os.path.join(self.bundle, "Samples"))
        os.makedirs(os.path.join(self.card, "Samples", "Packs"))
        for path in (os.path.join(self.bundle, "Samples", "kick.wav"), os.path.join(self.card, "Samples", "Packs", "snare.wav")):
            with open(path, "wb") as f:
                f.write(b"RIFF" + os.urandom(64))
        self.song = os.path.join(self.bundle, "DEMO.m8s")
        untidy_song().write_to_file(self.song)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = R.main([self.song, *args])
        return code, out.getvalue()

    def test_dry_run_writes_nothing(self):
        before = _read(self.song)
        code, out = self.run_cli("--card", self.card)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN", out)
        self.assertEqual(_read(self.song), before)
        self.assertFalse(os.path.exists(os.path.join(self.bundle, "Samples", "snare.wav")))

    def test_out_writes_a_new_file_and_leaves_the_song(self):
        before = _read(self.song)
        target = os.path.join(self.tmp.name, "out.m8s")
        code, _ = self.run_cli("--card", self.card, "--out", target)
        self.assertEqual(code, 0)
        self.assertEqual(_read(self.song), before)
        self.assertIsNone(M8Project.read_from_file(target).validate())

    def test_apply_backs_up_replaces_and_copies_the_sample(self):
        before = _read(self.song)
        code, out = self.run_cli("--card", self.card, "--apply")
        self.assertEqual(code, 0, out)
        backups = os.listdir(os.path.join(self.bundle, "Backup", "DEMO"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(_read(os.path.join(self.bundle, "Backup", "DEMO", backups[0])), before)
        new = M8Project.read_from_file(self.song)
        self.assertEqual(new.instruments[1].sample_path.strip(), "Samples/snare.wav")
        self.assertEqual(_read(os.path.join(self.bundle, "Samples", "snare.wav")),
                         _read(os.path.join(self.card, "Samples", "Packs", "snare.wav")))

    def test_apply_is_refused_when_the_song_changed_meanwhile(self):
        original = _read(self.song)
        with open(self.song, "ab") as f:
            f.write(b"x")
        with self.assertRaises(R.Refusal):
            R._apply(self.song, original, b"new", self.bundle)

    def test_missing_sample_is_a_warning_and_the_run_stops_at_verification_of_what_it_can(self):
        code, out = self.run_cli()                    # no --card: the absolute path cannot be resolved
        self.assertIn("WARN", out)

    def test_refusal_exits_nonzero(self):
        code, out = self.run_cli("--order", "1,2")
        self.assertEqual(code, 1)
        self.assertIn("REFUSING", out)


class TestAnalyse(unittest.TestCase):
    def test_reports_what_is_wrong(self):
        text = "\n".join(analyse(untidy_song()))
        for needle in ("orphan (content, never reached): ['C8']", "identical phrases (same track): [['77', '78']]",
                       "layout conformant (active from 0, one empty slot, parked after): False",
                       "instruments not owning their EQ: ['05']", "modulator", "not relative"):
            self.assertIn(needle, text)

    def test_a_clean_song_reports_clean(self):
        clean, _ = R.rationalise(untidy_song(), path_fixes=PATHS)
        text = "\n".join(analyse(clean))
        self.assertIn("numbering already clean", text)
        self.assertIn("layout conformant (active from 0, one empty slot, parked after): True", text)


if __name__ == "__main__":
    unittest.main()
