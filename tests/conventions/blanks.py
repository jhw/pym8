import unittest

from m8.api.chain import M8ChainStep
from m8.api.phrase import M8Note
from m8.api.playback import song_playback
from m8.api.project import M8Project
from m8.conventions import SILENT, rationalise as R
from m8.conventions.blanks import blank_chain, blank_slot, canonicalise_blanks
from tests.conventions.fixtures import chain, phrase, untidy_song

PATHS = {5: "Samples/snare.wav"}


class TestBlankSlot(unittest.TestCase):
    def test_second_digit_is_the_length(self):
        self.assertEqual([blank_slot(n) for n in (1, 4, 8, 12, 13, 16)],
                         [0xF1, 0xF4, 0xF8, 0xFC, 0xFD, 0xFE])

    def test_lengths_without_a_number(self):
        for length in (0, 14, 15, 17):
            with self.assertRaises(ValueError):
                blank_slot(length)


class TestCanonicalise(unittest.TestCase):
    def test_blank_chains_are_renumbered_by_length(self):
        p = M8Project.initialise()
        p.chains[0xFE] = blank_chain(8)
        p.chains[0xFD] = blank_chain(12)
        p.chains[0xFA] = blank_chain(4)
        p.chains[0x35] = blank_chain(8)
        p.song[0][0], p.song[0][1], p.song[1][0], p.song[2][0] = 0xFE, 0xFD, 0xFA, 0x35
        before = song_playback(p)
        canonicalise_blanks(p)
        self.assertEqual([p.song[0][0], p.song[0][1], p.song[1][0], p.song[2][0]], [0xF8, 0xFC, 0xF4, 0xF8])
        for slot in (0x35, 0xFA, 0xFD, 0xFE):
            self.assertTrue(p.chains[slot].is_empty())
        self.assertEqual(song_playback(p), before)

    def test_sixteen_steps_is_fe(self):
        p = M8Project.initialise()
        p.chains[0xF0] = blank_chain(16)
        p.chains[0xFE] = blank_chain(16)
        p.song[0][0], p.song[0][1] = 0xF0, 0xFE
        before = song_playback(p)
        canonicalise_blanks(p)
        self.assertEqual([p.song[0][0], p.song[0][1]], [0xFE, 0xFE])
        self.assertTrue(p.chains[0xF0].is_empty())
        self.assertEqual(sum(s.phrase == SILENT for s in p.chains[0xFE]), 16)
        self.assertEqual(song_playback(p), before)

    def test_content_in_a_needed_slot_is_moved_first(self):
        p = M8Project.initialise()
        phrase(p, 0x10, 0, M8Note.C_4)
        chain(p, 0xF8, 0x10)
        p.chains[0xFE] = blank_chain(8)
        p.song[0][0], p.song[0][1] = 0xF8, 0xFE
        before = song_playback(p)
        canonicalise_blanks(p)
        self.assertLess(p.song[0][0], 0xF0)
        self.assertEqual(p.song[0][1], 0xF8)
        self.assertEqual(song_playback(p), before)

    def test_content_in_phrase_fe_is_refused(self):
        p = M8Project.initialise()
        phrase(p, SILENT, 0, M8Note.C_4)
        with self.assertRaises(ValueError):
            canonicalise_blanks(p)

    def test_rationalise_verifies_a_song_with_old_blank_chains(self):
        p = untidy_song()
        p.chains[0xFE] = blank_chain(8)
        p.song[0][2] = 0xFE
        new, _ = R.rationalise(p, path_fixes=PATHS)
        self.assertEqual(new.song[0][2], 0xF8)
        failed = [m for ok, m in R.verify(p, M8Project.read(bytes(new.write()))) if not ok and "relative" not in m]
        self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
