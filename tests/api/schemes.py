import unittest

from m8.api.chain import M8ChainStep
from m8.api.instruments.wavsynth import M8Wavsynth
from m8.api.phrase import M8Note, M8PhraseStep
from m8.api.project import M8Project
from m8.api.remapper import NoFreeSlotError
from m8.api.schemes import column_scheme, column_slots, compact_scheme, normalise
from m8.api.song import COL_COUNT, EMPTY_CHAIN


def _phrase(project, index, note):
    project.phrases[index][0] = M8PhraseStep(note=note, velocity=0x7F, instrument=0)


def _chain(project, index, *phrases):
    for step, phrase in enumerate(phrases):
        project.chains[index][step] = M8ChainStep(phrase=phrase, transpose=0)


def _playback(project):
    """What the song plays, independent of slot numbers: for each song
    cell, the bytes of every phrase its chain steps through."""
    cells = []
    for r, row in enumerate(project.song):
        for col in range(COL_COUNT):
            chain = row[col]
            if chain == EMPTY_CHAIN:
                continue
            steps = [
                (bytes(project.phrases[s.phrase].write()), s.transpose)
                for s in project.chains[chain] if not s.is_empty()
            ]
            cells.append((r, col, steps))
    return cells


def _messy():
    """Track 1: chains 90, 45 (45 also used by track 3). Track 2: chain 61.
    Chain 90 -> phrases 150, 12; chain 45 -> phrase 12; chain 61 -> 33.
    Chain 200 (-> phrase 201) and phrase 7 have content but no song use."""
    p = M8Project.initialise()
    p.instruments[0] = M8Wavsynth(name="SYNTH")
    for index, note in ((150, M8Note.C_4), (12, M8Note.D_4), (33, M8Note.E_4),
                        (201, M8Note.F_4), (7, M8Note.G_4)):
        _phrase(p, index, note)
    _chain(p, 90, 150, 12)
    _chain(p, 45, 12)
    _chain(p, 61, 33)
    _chain(p, 200, 201)
    p.song[0][0] = 90
    p.song[1][0] = 45
    p.song[0][1] = 61
    p.song[2][2] = 45
    return p


class TestCompactScheme(unittest.TestCase):
    def test_numbers_by_first_use_then_orphans(self):
        remap = compact_scheme(_messy())
        self.assertEqual(remap.chains, {90: 0, 45: 1, 61: 2, 200: 3})
        self.assertEqual(remap.phrases, {150: 0, 12: 1, 33: 2, 201: 3, 7: 4})

    def test_normalise_preserves_playback_and_clears_sources(self):
        p = _messy()
        before = _playback(p)
        normalise(p, compact_scheme(p))
        self.assertEqual(_playback(p), before)
        self.assertEqual(p.song[2][2], 1)
        for old in (90, 45, 61, 200):
            self.assertTrue(p.chains[old].is_empty())
        for old in (150, 12, 33, 201, 7):
            self.assertTrue(p.phrases[old].is_empty())
        self.assertEqual(p.check_references(), [])

    def test_already_compact_is_identity(self):
        p = _messy()
        normalise(p, compact_scheme(p))
        remap = compact_scheme(p)
        self.assertTrue(all(src == dst for src, dst in remap.chains.items()))
        self.assertTrue(all(src == dst for src, dst in remap.phrases.items()))


class TestColumnScheme(unittest.TestCase):
    def test_tens_from_10(self):
        remap = column_scheme(_messy())
        # Chain 45 is shared with track 3 but owned by track 1.
        self.assertEqual(remap.chains, {90: 0x10, 45: 0x11, 61: 0x20, 200: 0xFE})
        self.assertEqual(remap.phrases, {150: 0x10, 12: 0x11, 33: 0x20, 201: 0xFE, 7: 0xFD})

    def test_tens_from_00(self):
        remap = column_scheme(_messy(), base=0x00)
        self.assertEqual(remap.chains[90], 0x00)
        self.assertEqual(remap.chains[61], 0x10)

    def test_normalise_preserves_playback(self):
        for base in (0x00, 0x10):
            p = _messy()
            before = _playback(p)
            normalise(p, column_scheme(p, base=base))
            self.assertEqual(_playback(p), before)
            self.assertEqual(p.check_references(), [])

    def test_overflow_blocks(self):
        self.assertEqual(column_slots(0)[16:18], [0x90, 0x91])
        self.assertEqual(column_slots(7)[:2], [0x80, 0x81])
        self.assertEqual(column_slots(7)[16:18], [0x00, 0x01])
        self.assertEqual(column_slots(0, base=0x00)[16], 0x80)
        # 0xF0 block skips 0xFF, the empty marker.
        self.assertEqual(len(column_slots(7, base=0x00)), 31)
        self.assertEqual(column_slots(7, base=0x00)[-1], 0xFE)

    def test_track_spills_into_overflow_block(self):
        p = M8Project.initialise()
        for i in range(20):
            _phrase(p, i, M8Note.C_4)
            _chain(p, i, i)
            p.song[i][0] = i
        remap = column_scheme(p)
        self.assertEqual(remap.chains[15], 0x1F)
        self.assertEqual(remap.chains[16], 0x90)
        self.assertEqual(remap.phrases[19], 0x93)

    def test_track_too_big_raises(self):
        p = M8Project.initialise()
        for i in range(33):
            _chain(p, i, 0)
            p.song[i][0] = i
        with self.assertRaises(NoFreeSlotError):
            column_scheme(p)

    def test_bad_base_raises(self):
        with self.assertRaises(ValueError):
            column_scheme(_messy(), base=0x08)


if __name__ == "__main__":
    unittest.main()
