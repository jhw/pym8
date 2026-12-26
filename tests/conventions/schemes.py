import unittest

from m8.api.chain import M8ChainStep
from m8.api.instruments.wavsynth import M8Wavsynth
from m8.api.phrase import M8Note, M8PhraseStep
from m8.api.playback import song_playback
from m8.api.project import M8Project
from m8.api.remapper import NoFreeSlotError
from m8.conventions import SILENT
from m8.conventions.schemes import column_scheme, column_slots, compact_scheme, normalise
from m8.api.song import COL_COUNT


def _phrase(project, index, note):
    project.phrases[index][0] = M8PhraseStep(note=note, velocity=0x7F, instrument=0)


def _chain(project, index, *phrases):
    for step, phrase in enumerate(phrases):
        project.chains[index][step] = M8ChainStep(phrase=phrase, transpose=0)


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
        before = song_playback(p)
        normalise(p, compact_scheme(p))
        self.assertEqual(song_playback(p), before)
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
        # Unused content goes to the top free slots, below the reserved FE.
        self.assertEqual(remap.chains, {90: 0x10, 45: 0x11, 61: 0x20, 200: 0xEF})
        self.assertEqual(remap.phrases, {150: 0x10, 12: 0x11, 33: 0x20, 201: 0xFD, 7: 0xFC})

    def test_tens_from_00(self):
        remap = column_scheme(_messy(), base=0x00)
        self.assertEqual(remap.chains[90], 0x00)
        self.assertEqual(remap.chains[61], 0x10)

    def test_normalise_preserves_playback(self):
        for base in (0x00, 0x10):
            p = _messy()
            before = song_playback(p)
            normalise(p, column_scheme(p, base=base))
            self.assertEqual(song_playback(p), before)
            self.assertEqual(p.check_references(), [])

    def test_overflow_blocks(self):
        self.assertEqual(column_slots(0)[16:18], [0x90, 0x91])
        self.assertEqual(column_slots(7)[:2], [0x80, 0x81])
        self.assertEqual(column_slots(7)[16:18], [0x00, 0x01])
        self.assertEqual(column_slots(0, base=0x00)[16], 0x80)
        # 0xF0 block skips 0xFE (reserved) and 0xFF (empty): 16 + 14.
        self.assertEqual(len(column_slots(7, base=0x00)), 30)
        self.assertEqual(column_slots(7, base=0x00)[-1], 0xFD)
        self.assertEqual(len(column_slots(6)), 30)
        for col in range(COL_COUNT):
            for base in (0x00, 0x10):
                self.assertNotIn(SILENT, column_slots(col, base))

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

    def test_track_over_its_blocks_borrows_unused_ones(self):
        p = M8Project.initialise()
        for i in range(40):
            _chain(p, i, 0)
            p.song[i][0] = i
        remap = column_scheme(p)
        self.assertEqual(remap.chains[31], 0x9F)
        self.assertEqual(remap.chains[32], 0x20)     # track 2's block is idle, so it is borrowed
        self.assertEqual(remap.chains[39], 0x27)

    def test_borrower_never_takes_a_slot_another_track_uses(self):
        p = M8Project.initialise()
        for i in range(34):
            _chain(p, i, 0)
            p.song[i][0] = i
        _chain(p, 100, 0)
        p.song[0][1] = 100                           # track 2 uses 0x20 itself
        remap = column_scheme(p)
        self.assertEqual(remap.chains[100], 0x20)
        self.assertNotIn(0x20, [v for k, v in remap.chains.items() if k != 100])

    def test_track_7_borrows_from_the_next_blocks(self):
        remap = column_scheme(_track_with_chains(6, 33))
        # Own block 0x70-0x7F only (F0-FE are blank chains), then 0x80 onwards.
        self.assertEqual(remap.chains[15], 0x7F)
        self.assertEqual([remap.chains[i] for i in (16, 29, 32)], [0x80, 0x8D, 0x90])

    def test_bad_base_raises(self):
        with self.assertRaises(ValueError):
            column_scheme(_messy(), base=0x08)



def _track_with_chains(col, count):
    p = M8Project.initialise()
    for i in range(count):
        _chain(p, i, 0)
        p.song[i][col] = i
    return p


class TestReservedSlots(unittest.TestCase):
    """Phrase FE is the blank phrase and chains F0-FE are blank chains:
    never moved, never a destination."""

    def _with_blank(self):
        p = _messy()
        _chain(p, 0xF8, *[SILENT] * 8)
        p.chains[90][2] = M8ChainStep(phrase=SILENT, transpose=0)
        p.song[3][0] = 0xF8
        p.song[0][4] = 0xF8
        return p

    def test_blanks_survive_every_scheme(self):
        for scheme in (compact_scheme, column_scheme, lambda p: column_scheme(p, base=0x00)):
            p = self._with_blank()
            blank = bytes(p.chains[0xF8].write())
            before = song_playback(p)
            remap = scheme(p)
            self.assertNotIn(0xF8, remap.chains)
            self.assertNotIn(SILENT, remap.phrases)
            self.assertFalse(set(range(0xF0, 0x100)) & set(remap.chains.values()))
            self.assertNotIn(SILENT, remap.phrases.values())
            normalise(p, remap)
            self.assertEqual(p.song[3][0], 0xF8)
            self.assertEqual(p.song[0][4], 0xF8)
            self.assertEqual(p.chains[remap.chains[90]][2].phrase, SILENT)
            self.assertEqual(bytes(p.chains[0xF8].write()), blank)
            self.assertEqual(song_playback(p), before)

    def test_content_in_an_f_chain_is_moved_out(self):
        p = _messy()
        _chain(p, 0xF0, 33)
        p.song[0][5] = 0xF0
        before = song_playback(p)
        normalise(p, column_scheme(p))
        self.assertEqual(p.song[0][5], 0x60)
        self.assertEqual(song_playback(p), before)

    def test_track_7_holds_16_chains_of_its_own(self):
        self.assertEqual(column_scheme(_track_with_chains(6, 16)).chains[15], 0x7F)
        self.assertEqual(column_scheme(_track_with_chains(6, 17)).chains[16], 0x80)

    def test_compact_skips_the_reserved_slots(self):
        p = M8Project.initialise()
        for i in range(0xF0):
            _chain(p, i, 0)
        remap = compact_scheme(p)
        self.assertEqual(remap.chains, {i: i for i in range(0xF0)})


if __name__ == "__main__":
    unittest.main()
