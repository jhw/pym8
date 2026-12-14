import os
import tempfile
import unittest

from m8.api.instruments.sampler import M8Sampler
from m8.api.modulator import M8AHDModulator, M8LFOModulator, M8TrigModulator
from m8.api.project import M8Project
from m8.conventions import layout
from tests.conventions.fixtures import untidy_song


class TestSongPage(unittest.TestCase):
    def test_a_blank_row_separates_patches(self):
        self.assertEqual(layout.patches(untidy_song()), [(0, 0), (2, 2)])
        p = untidy_song()
        p.song[1][4] = 0x90                       # fills the gap: one patch of three rows
        self.assertEqual(layout.patches(p), [(0, 2)])

    def test_reachable_and_duplicates(self):
        p = untidy_song()
        chains, phrases = layout.reachable(p)
        self.assertEqual(chains, {0x44, 0x90, 0x91})
        self.assertEqual(phrases, {0x77, 0x78, 0x33, 0x34})
        phrase_groups, chain_groups = layout.duplicates(p)
        self.assertEqual(phrase_groups, [[0x77, 0x78]])
        self.assertEqual(chain_groups, [])


class TestInstrumentLayout(unittest.TestCase):
    def test_active_and_parked(self):
        lay = layout.instrument_layout(untidy_song())
        self.assertEqual(lay.active, [3, 5, 9])
        self.assertEqual(lay.parked, [20])
        self.assertFalse(lay.conformant)

    def test_conformant_when_active_from_zero_then_gap_then_parked(self):
        p = untidy_song()
        for src, dst in ((3, 0), (5, 1), (9, 2), (20, 4)):
            p.instruments[dst] = p.instruments[src].clone()
        for src in (3, 5, 9, 20):
            if src not in (0, 1, 2, 4):
                p.instruments.clear_slot(src)
        for step in range(16):
            for ph in (0x77, 0x78, 0x33, 0x34, 0xC9, 0x07):
                s = p.phrases[ph][step]
                if s.instrument != 255:
                    s.instrument = {3: 0, 5: 1, 9: 2}[s.instrument]
        lay = layout.instrument_layout(p)
        self.assertEqual((lay.active, lay.parked, lay.conformant), ([0, 1, 2], [4], True))

    def test_eq_ownership(self):
        self.assertEqual(layout.eq_ownership_problems(untidy_song()), [5])      # NO_EQ


class TestModulators(unittest.TestCase):
    def setUp(self):
        self.defaults = layout.default_modulators(M8Project.initialise())

    def _sampler(self, *mods):
        ins = M8Sampler(name="X")
        for k in range(4):
            ins.modulators[k] = self.defaults[k].clone()
        for k, m in mods:
            ins.modulators[k] = m
        return ins

    @staticmethod
    def _on(modulator_cls, destination):
        m = modulator_cls()
        m.destination = destination
        return m

    def test_default_modulators_are_envelope_envelope_lfo_lfo_and_off(self):
        self.assertEqual([type(m) for m in self.defaults], [M8AHDModulator, M8AHDModulator, M8LFOModulator, M8LFOModulator])
        self.assertTrue(all(m.destination == 0 for m in self.defaults))

    def test_a_clean_instrument_has_no_problems(self):
        ins = self._sampler((0, self._on(M8AHDModulator, 1)), (2, self._on(M8LFOModulator, 3)))
        self.assertEqual(layout.modulator_problems(ins, self.defaults), [])

    def test_lfo_in_envelope_slot_is_moved(self):
        ins = self._sampler((0, self._on(M8LFOModulator, 2)))
        self.assertEqual(layout.modulator_problems(ins, self.defaults), [1, 3])
        fixed = layout.compact_modulators(ins, self.defaults)
        self.assertIsInstance(fixed[2], M8LFOModulator)
        self.assertEqual(fixed[2].destination, 2)
        self.assertTrue(all(m.destination == 0 for k, m in enumerate(fixed) if k != 2))

    def test_trig_counts_as_an_envelope(self):
        ins = self._sampler((2, self._on(M8TrigModulator, 4)))
        fixed = layout.compact_modulators(ins, self.defaults)
        self.assertIsInstance(fixed[0], M8TrigModulator)

    def test_third_lfo_overflows_into_a_free_envelope_slot_and_is_stable(self):
        ins = self._sampler((0, self._on(M8LFOModulator, 5)), (1, self._on(M8LFOModulator, 6)),
                            (2, self._on(M8LFOModulator, 7)), (3, self._on(M8AHDModulator, 1)))
        self.assertNotEqual(layout.modulator_problems(ins, self.defaults), [])
        fixed = layout.compact_modulators(ins, self.defaults)
        for k, m in enumerate(fixed):
            ins.modulators[k] = m
        self.assertEqual(layout.modulator_problems(ins, self.defaults), [])     # idempotent


class TestSamplers(unittest.TestCase):
    def test_flags_absolute_paths_and_pointless_transpose(self):
        p = untidy_song()
        p.instruments[3].transpose = 1                      # plays one pitch only
        problems = dict(layout.sampler_problems(p))
        self.assertIn("transpose ON", problems[3])
        self.assertIn("not relative", problems[5])

    def test_transpose_is_fine_when_it_plays_several_pitches(self):
        p = untidy_song()
        p.instruments[3].transpose = 1
        p.chains[0x44][1].transpose = 5                    # same phrase, another pitch
        self.assertNotIn(3, dict(layout.sampler_problems(p)))

    def test_unreferenced_samples(self):
        p = untidy_song()
        with tempfile.TemporaryDirectory() as bundle:
            os.makedirs(os.path.join(bundle, "Samples"))
            for name in ("KICK.wav", "unused.wav", "._stub.wav"):
                open(os.path.join(bundle, "Samples", name), "wb").close()
            self.assertEqual(layout.unreferenced_samples(p, bundle), ["unused.wav"])    # matched case-insensitively


if __name__ == "__main__":
    unittest.main()
