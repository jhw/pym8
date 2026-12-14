import unittest

from m8.api.chain import M8ChainStep
from m8.api.instruments.wavsynth import M8Wavsynth
from m8.api.phrase import M8Note, M8PhraseStep
from m8.api.playback import instrument_bytes, song_playback
from m8.api.project import M8Project
from m8.api.remapper import Remapping, renumber


def _song():
    p = M8Project.initialise()
    p.instruments[0] = M8Wavsynth(name="A")
    p.phrases[5][0] = M8PhraseStep(note=M8Note.C_4, velocity=0x7F, instrument=0)
    p.chains[2][0] = M8ChainStep(phrase=5, transpose=3)
    p.song[0][0] = 2
    return p


class TestSongPlayback(unittest.TestCase):
    def test_renumbering_does_not_change_playback(self):
        p = _song()
        before = song_playback(p)
        renumber(p, Remapping(chains={2: 9}, phrases={5: 77}))
        self.assertEqual(p.song[0][0], 9)
        self.assertEqual(song_playback(p), before)

    def test_a_different_note_is_a_different_playback(self):
        p, q = _song(), _song()
        q.phrases[5][0] = M8PhraseStep(note=M8Note.D_4, velocity=0x7F, instrument=0)
        self.assertNotEqual(song_playback(p), song_playback(q))

    def test_a_different_transpose_is_a_different_playback(self):
        p, q = _song(), _song()
        q.chains[2][0] = M8ChainStep(phrase=5, transpose=4)
        self.assertNotEqual(song_playback(p), song_playback(q))

    def test_blank_cell_is_absent_and_empty_chain_is_not(self):
        p = _song()
        p.song[1][0] = 100                        # an empty chain, not a blank cell
        playback = song_playback(p)
        self.assertNotIn((2, 0), playback)
        self.assertEqual(playback[(1, 0)], ())

    def test_instrument_is_identified_by_content_not_slot(self):
        p, q = _song(), _song()
        q.instruments[1] = q.instruments[0].clone()
        q.instruments[0] = M8Wavsynth(name="B")
        q.phrases[5][0] = M8PhraseStep(note=M8Note.C_4, velocity=0x7F, instrument=1)
        self.assertEqual(song_playback(p), song_playback(q))      # same sound, other slot
        q.instruments[1].name = "CHANGED"
        self.assertNotEqual(song_playback(p), song_playback(q))   # other sound

    def test_custom_instrument_key_can_ignore_fields(self):
        p, q = _song(), _song()
        q.instruments[0].name = "RENAMED"
        self.assertNotEqual(song_playback(p), song_playback(q))
        ignore_name = lambda proj, slot: bytes(proj.instruments[slot].write())[12:]
        self.assertEqual(song_playback(p, instrument_key=ignore_name),
                         song_playback(q, instrument_key=ignore_name))

    def test_default_key_is_instrument_bytes(self):
        p = _song()
        self.assertEqual(instrument_bytes(p, 0), bytes(p.instruments[0].write()))
