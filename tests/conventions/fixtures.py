"""Shared fixture: a deliberately untidy song for the conventions tests."""
from m8.api.chain import M8ChainStep
from m8.api.instruments.sampler import M8Sampler
from m8.api.instruments.wavsynth import M8Wavsynth
from m8.api.modulator import M8LFOModulator
from m8.api.phrase import M8Note, M8PhraseStep
from m8.api.project import M8Project


def phrase(project, index, instrument, *notes):
    for step, note in enumerate(notes):
        project.phrases[index][step] = M8PhraseStep(note=note, velocity=0x7F, instrument=instrument)


def chain(project, index, *phrases, transpose=0):
    for step, ph in enumerate(phrases):
        project.chains[index][step] = M8ChainStep(phrase=ph, transpose=transpose)


def untidy_song():
    """What is wrong with it:

    - instruments sit at 3 (KICK), 5 (SNARE, no EQ, absolute sample path),
      9 (BASS, an LFO in modulator slot 1) and 20 (SPARE, never played);
    - chain 0x44 has two identical phrases (0x77, 0x78) on track 1;
    - chain 0xC8 / phrase 0xC9 and phrase 0x07 are orphans;
    - chains and phrases are numbered all over the place.
    """
    p = M8Project.initialise()
    kick = M8Sampler(name="KICK")
    kick.sample_path = "Samples/kick.wav"
    kick.associated_eq = 3
    snare = M8Sampler(name="SNARE")
    snare.sample_path = "/Samples/Packs/snare.wav"
    snare.associated_eq = 0x80                       # NO_EQ
    bass = M8Wavsynth(name="BASS")
    bass.associated_eq = 9
    bass.modulators[0] = M8LFOModulator()
    bass.modulators[0].destination = 1
    spare = M8Wavsynth(name="SPARE")
    spare.associated_eq = 20
    p.instruments[3], p.instruments[5], p.instruments[9], p.instruments[20] = kick, snare, bass, spare

    phrase(p, 0x77, 3, M8Note.C_4, M8Note.C_4)
    phrase(p, 0x78, 3, M8Note.C_4, M8Note.C_4)           # identical to 0x77
    phrase(p, 0x33, 5, M8Note.D_4)
    phrase(p, 0x34, 9, M8Note.E_4, M8Note.G_4)
    phrase(p, 0xC9, 3, M8Note.F_4)                        # reached only by orphan chain 0xC8
    phrase(p, 0x07, 3, M8Note.A_4)                        # reached by nothing
    chain(p, 0x44, 0x77, 0x78)
    chain(p, 0x90, 0x33)
    chain(p, 0x91, 0x34)
    chain(p, 0xC8, 0xC9)
    p.song[0][0], p.song[0][1], p.song[0][3] = 0x44, 0x90, 0x91
    p.song[2][0] = 0x44
    return p
