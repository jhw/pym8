#!/usr/bin/env python3
"""Demo: renumber a project's chains and phrases to a tidy scheme.

Builds a project whose chain/phrase numbering grew organically, then
writes one copy per scheme from m8.conventions.schemes:

  COMPACT.m8s   chains and phrases 00, 01, 02, ... in order of first use
  COLS-10.m8s   track 1 at 0x10, track 2 at 0x20, ... (overflow +0x80)
  COLS-00.m8s   the same, starting track 1 at 0x00

Instruments, tables and EQs keep their slots.

Output: tmp/demos/normalise_song/
"""
from pathlib import Path

from m8.api.chain import M8ChainStep
from m8.api.instruments.wavsynth import M8Wavsynth, M8WavShape
from m8.api.modulator import M8AHDModulator
from m8.api.phrase import M8Note, M8PhraseStep
from m8.api.project import M8Project
from m8.conventions.schemes import column_scheme, compact_scheme, normalise


OUTPUT_DIR = Path("tmp/demos/normalise_song")
BPM = 128

SCHEMES = {
    "COMPACT": compact_scheme,
    "COLS-10": lambda p: column_scheme(p, base=0x10),
    "COLS-00": lambda p: column_scheme(p, base=0x00),
}


def build_messy_project():
    """A project that plays fine but whose slot numbering has no
    structure — as if it grew organically over an editing session:
    instruments, phrases, and chains scattered across whatever index
    happened to be free at the time.

    Layout (by column):
      col 0 (drums): chain 90 (main, rows 0-6) + chain 45 (fill, row 7)
                      -> phrase 150 (main) + phrase 12 (fill)
                      -> instruments 77 (KICK), 3 (SNARE)
      col 1 (bass):   chain 61 (rows 0-7) -> phrase 33 -> instrument 5 (BASS)
      col 2 (lead):   chain 199 (rows 0-7) -> phrase 210 -> instrument 101 (LEAD)
    """
    p = M8Project.initialise()
    p.metadata.name = "MESSY"
    p.metadata.tempo = BPM

    kick = M8Wavsynth(name="KICK")
    kick.shape = M8WavShape.PULSE50
    kick.pitch = 0x18
    kick.cutoff = 0xC0
    kick.modulators[0] = M8AHDModulator(destination=1, amount=0xFF, attack=0x00, hold=0x00, decay=0x18)
    p.instruments[77] = kick

    snare = M8Wavsynth(name="SNARE")
    snare.shape = M8WavShape.NOISE
    snare.cutoff = 0x80
    snare.modulators[0] = M8AHDModulator(destination=1, amount=0xFF, attack=0x00, hold=0x00, decay=0x28)
    p.instruments[3] = snare

    bass = M8Wavsynth(name="BASS")
    bass.shape = M8WavShape.SAW
    bass.cutoff = 0x70
    bass.resonance = 0x60
    p.instruments[5] = bass

    lead = M8Wavsynth(name="LEAD")
    lead.shape = M8WavShape.TRIANGLE
    lead.cutoff = 0xA0
    lead.pan = 0x80
    p.instruments[101] = lead

    # Drums — main groove + a fill for the last row of the pattern
    main_drum_phrase = p.phrases[150]
    for step in (0, 4, 8, 12):
        main_drum_phrase[step] = M8PhraseStep(note=M8Note.C_4, velocity=0x7F, instrument=77)
    for step in (4, 12):
        main_drum_phrase[step] = M8PhraseStep(note=M8Note.E_4, velocity=0x7F, instrument=3)

    fill_drum_phrase = p.phrases[12]
    for step in (0, 2, 4, 6, 8, 10, 12, 14):
        fill_drum_phrase[step] = M8PhraseStep(note=M8Note.C_4, velocity=0x7F, instrument=77)
    for step in (1, 3, 5, 7, 9, 11, 13, 15):
        fill_drum_phrase[step] = M8PhraseStep(note=M8Note.E_4, velocity=0x60, instrument=3)

    p.chains[90][0] = M8ChainStep(phrase=150, transpose=0)
    p.chains[45][0] = M8ChainStep(phrase=12, transpose=0)

    # Bass — simple root-fifth line
    bass_phrase = p.phrases[33]
    for step, note in ((0, M8Note.C_2), (4, M8Note.C_2), (8, M8Note.GS_2), (12, M8Note.C_2)):
        bass_phrase[step] = M8PhraseStep(note=note, velocity=0x7F, instrument=5)
    p.chains[61][0] = M8ChainStep(phrase=33, transpose=0)

    # Lead — a short melodic hook
    lead_phrase = p.phrases[210]
    for step, note in ((0, M8Note.E_4), (4, M8Note.G_4), (8, M8Note.C_5), (12, M8Note.G_4)):
        lead_phrase[step] = M8PhraseStep(note=note, velocity=0x6F, instrument=101)
    p.chains[199][0] = M8ChainStep(phrase=210, transpose=0)

    for row in range(8):
        p.song[row][0] = 45 if row == 7 else 90
        p.song[row][1] = 61
        p.song[row][2] = 199

    return p


def describe(project):
    for col, label in enumerate(("drums", "bass ", "lead ")):
        chains = sorted({project.song[r][col] for r in range(8)})
        phrases = sorted({s.phrase for c in chains for s in project.chains[c] if not s.is_empty()})
        print(f"  track {col + 1} ({label}) chains {[f'{c:02X}' for c in chains]}"
              f"  phrases {[f'{p:02X}' for p in phrases]}")


def main():
    print("Before:")
    describe(build_messy_project())

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, scheme in SCHEMES.items():
        project = build_messy_project()
        normalise(project, scheme(project))
        project.metadata.name = name
        problems = project.check_references()
        assert not problems, problems

        print(f"\n{name}:")
        describe(project)
        out_path = OUTPUT_DIR / f"{name}.m8s"
        project.write_to_file(str(out_path))
        print(f"  wrote {out_path}")

    print("\nship to your M8 with: python tools/sync.py push")


if __name__ == "__main__":
    main()
