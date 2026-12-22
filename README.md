# pym8

A Python library for reading and writing Dirtywave M8 tracker files.

## Overview

pym8 lets you create, read, and edit M8 projects (`.m8s`) and single-instrument exports (`.m8i`) programmatically. The M8 is a portable music tracker/synthesizer by [Dirtywave](https://dirtywave.com/products/m8-tracker). pym8 is a Python port of [m8-file-parser](https://github.com/Twinside/m8-file-parser); target firmware is **6.0+**, modelled up to the **6.6** layout.

What it covers:
- All seven instrument types (Wavsynth, Macrosynth, Sampler, MIDIOut, FMSynth, HyperSynth, External)
- All six modulator types (AHD, ADSR, Drum, LFO, Trig, Tracking) as distinct classes
- Phrases (notes + FX), chains, song matrix, instrument slots
- Tables (256 × 16-step modulation grids — transpose, velocity, 3 FX per step)
- 3-band parametric EQ (132 slots, 7 EQ types × 5 stereo modes) — per-instrument, effect-section, and global
- Mixer settings (master volume, 8 track volumes, send levels, DJ filter, limiter, OTT), MIDI settings (sync, transport, per-track input routing), effects settings (chorus / delay / reverb knobs, OTT config), MIDI mappings (128 controller routings), grooves (32 timing curves with per-groove PPQN, 6.5+), song-step and row bookmarks (row bookmarks 6.6+), and scales (16 microtonal tuning maps)
- FX command enums for Sequence, Sampler, Mixer (firmware 6.2), and Modulator FX groups
- Audio helpers: sample-chain WAV builder, slice-point WAV writer

What it doesn't cover: theme/UI colors (separate `.m8c` file format, not part of `.m8s` projects). Everything else from the M8 project file is editable from Python.

## Install

```bash
pip install -e ".[demos]"
```

Requires Python 3.10+. `pydub` (sample tooling) is a core dependency; `pyyaml` is only needed by the demo preset loader, hence the `demos` extra. Drop `[demos]` if you only want the library.

## Quick start

```python
from m8.api.project import M8Project
from m8.api.instruments.sampler import M8Sampler
from m8.api.phrase import M8Phrase, M8PhraseStep, M8Note
from m8.api.chain import M8Chain, M8ChainStep

project = M8Project.initialise()
project.metadata.name = "MY-SONG"
project.metadata.tempo = 140

# Instrument — parameters are typed descriptor attributes
kick = M8Sampler(name="KICK", sample_path="samples/kick.wav")
kick.delay_send = 0x80
project.instruments[0] = kick

# Phrase — four-on-the-floor
phrase = M8Phrase()
for step in (0, 4, 8, 12):
    phrase[step] = M8PhraseStep(note=M8Note.C_4, velocity=0x6F, instrument=0x00)
project.phrases[0] = phrase

# Chain references the phrase; song row 0 track 0 plays the chain
project.chains[0] = M8Chain()
project.chains[0][0] = M8ChainStep(phrase=0x00, transpose=0x00)
project.song[0][0] = 0x00

project.write_to_file("MY-SONG.m8s")
```

Reading an existing file:

```python
project = M8Project.read_from_file("existing-song.m8s")
print(project.metadata.name, project.metadata.tempo)
for i, inst in enumerate(project.instruments):
    if hasattr(inst, "name"):
        print(f"  {i:02X}: {type(inst).__name__} {inst.name!r}")
```

## Inspecting a project

Everything prints readably, and `to_dict()` turns the whole song into plain data:

```python
project = M8Project.read_from_file("SONG.m8s")
project               # M8Project('SONG', firmware 6.6.2, tempo 168, 52 song rows, 68 chains, ...)
project.phrases       # M8Phrases(148 used of 255: 0-61, 80-82, ...)
project.phrases[0]    # M8Phrase({12: M8PhraseStep(note=C_4, velocity=0x64, instrument=0x08)})
project.instruments   # M8Instruments(18 used of 128: 0: Sampler 'KICK.wav', ...)
project.instruments[2].limit   # M8LimiterType.POSTAD — enum fields read as their enum

import json
json.dumps(project.to_dict())   # big collections list only the slots in use
```

Byte values print in hex, as on the M8's screen; enum values print by name.

## Instruments

Parameters are exposed as typed descriptor attributes. Setting an out-of-range value raises `ValueError`; enum-typed fields accept either an enum member or a raw int.

| Class | Type ID | Purpose |
|---|---|---|
| `M8Wavsynth` | 0 | Wavetable synthesizer (70 shapes) |
| `M8Macrosynth` | 1 | Mutable Instruments Braids algorithms (45 shapes) |
| `M8Sampler` | 2 | Sample playback with slicing/looping/pitch modes |
| `M8MIDIOut` | 3 | Pure MIDI output to external gear (10 CC slots) |
| `M8FMSynth` | 4 | 4-operator FM synthesizer |
| `M8HyperSynth` | 5 | 6-oscillator detuned-stack synth with 16-slot chord matrix |
| `M8External` | 6 | Audio-input routing with 4 CC slots |

> **MIDIOut vs External.** `M8MIDIOut` (type 3) is what you want for sequencing external hardware/software synths over MIDI — 10 CC slots, port enum including `INTERNAL`. `M8External` (type 6) routes external *audio* into the M8's effect chain and has a small MIDI CC capability alongside. The MIDI demos in this repo all use `M8MIDIOut`.

### Examples

```python
# Wavsynth
from m8.api.instruments.wavsynth import M8Wavsynth, M8WavShape
w = M8Wavsynth(name="LEAD")
w.shape = M8WavShape.SAW
w.size = 0x80
w.cutoff = 0xA0

# Macrosynth (Braids-based)
from m8.api.instruments.macrosynth import M8Macrosynth, M8MacroShape
m = M8Macrosynth(name="BASS")
m.shape = M8MacroShape.CSAW
m.timbre = 0x60
m.colour = 0x40

# Sampler
from m8.api.instruments.sampler import M8Sampler, M8PlayMode
from m8.api.instrument import M8FilterType
s = M8Sampler(name="SNARE", sample_path="samples/snare.wav")
s.play_mode = M8PlayMode.FWDLOOP
s.filter_type = M8FilterType.LOWPASS
s.cutoff = 0xC0
s.chorus_send = 0x40

# FM synth
from m8.api.instruments.fmsynth import M8FMSynth, M8FMAlgo, M8FMWave
fm = M8FMSynth(name="BELL")
fm.algo = M8FMAlgo.A_B_C_D
fm.op_a_shape = M8FMWave.SIN
fm.op_b_ratio = 0x02

# MIDI out
from m8.api.instruments.midiout import M8MIDIOut, M8MIDIPort
mout = M8MIDIOut(name="TB-03")
mout.port = M8MIDIPort.MIDI
mout.channel = 0
mout.cca_num = 71      # CC for resonance
mout.cca_val = 0x40

# HyperSynth (6-oscillator stack + chord matrix)
from m8.api.instruments.hypersynth import M8HyperSynth, M8Chord
hs = M8HyperSynth(name="STACK")
hs.swarm = 0x80              # spread amount
hs.width = 0x40              # stereo width
hs.default_chord = [0, 4, 7, 0, 0, 0, 0]  # plays a major triad by default
# Slot 0 = root + 5th + octave on oscillators 0, 1, 2
hs.chords[0] = M8Chord(mask=0b00000111, offsets=[0, 7, 12, 0, 0, 0])
from m8.api.instruments.hypersynth import M8HyperSynthShape
hs.shape = M8HyperSynthShape.SINE_FOLD     # firmware 6.6+

# External (audio in)
from m8.api.instruments.external import M8External, M8ExternalPort, M8ExternalInput
ext = M8External(name="GUITAR")
ext.port = M8ExternalPort.MIDI
ext.input = M8ExternalInput.LINE_IN_LR
ext.cutoff = 0xC0
```

## Modulators

Each instrument has 4 modulator slots. Modulators are typed subclasses — to change a slot's type, replace the slot.

```python
from m8.api.modulator import M8AHDModulator, M8LFOModulator, M8LFOShape
from m8.api.instruments.macrosynth import M8MacrosynthModDest

inst = M8Macrosynth(name="LEAD")
inst.modulators[0] = M8AHDModulator(
    destination=M8MacrosynthModDest.VOLUME,
    amount=0xFF,
    attack=0x00,
    decay=0x80,
)
inst.modulators[2] = M8LFOModulator(
    destination=M8MacrosynthModDest.CUTOFF,
    amount=0x60,
    shape=M8LFOShape.SIN,
    freq=0x20,
)
```

The six modulator classes:
- `M8AHDModulator` — Attack / Hold / Decay envelope
- `M8ADSRModulator` — Attack / Decay / Sustain / Release envelope
- `M8DrumModulator` — Peak / Body / Decay
- `M8LFOModulator` — shape / trigger_mode / freq / retrigger
- `M8TrigModulator` — Attack / Hold / Decay / Source
- `M8TrackingModulator` — Source / Low / High values

## Instrument files (`.m8i`)

An `.m8i` export holds one instrument plus its table and, if the instrument had one assigned, its EQ. `M8InstrumentFile` reads and writes all three, and `M8Project` moves them in and out with the table in the instrument's own slot (the firmware ties instrument N to table N) and the EQ, if any, there too.

```python
from m8.api.instrument_file import M8InstrumentFile

f = M8InstrumentFile.read_from_file("/Volumes/M8/Instruments/Drums/KICK.m8i")
f.instrument      # M8FMSynth / M8Sampler / ... — same class as in a project
f.table           # M8Table — the instrument's own table
f.eq              # M8Eq, or None

slot = project.import_instrument(f)          # first empty slot, or slot=N
project.export_instrument(slot).write_to_file("KICK-COPY.m8i")

M8InstrumentFile(M8Wavsynth(name="LEAD")).write_to_file("LEAD.m8i")
```

Importing replaces whatever is in instrument/table/EQ slot N. FX in the imported table that reference other instruments, tables or EQs keep the source project's numbers.

Files from firmware before 3.0 use an older untyped modulator layout. They're converted on read but can't be written back.

## EQ

Every project ships 132 EQ slots: 128 instrument EQs (0–127), then the 3 effect-section EQs and the global EQ (128–131). Each EQ has three bands (low / mid / high), each band has a filter type, stereo processing mode, frequency, gain, and Q:

```python
from m8.api.project import M8Project
from m8.api.eq import M8EqType, M8EqMode, NO_EQ
from m8.api.instruments.wavsynth import M8Wavsynth

project = M8Project.initialise()

# Bind instrument 0 to EQ 0 — any instrument can use any EQ 0-127
w = M8Wavsynth(name="EQUALIZED")
w.associated_eq = 0
project.instruments[0] = w

project.eqs[0].low.eq_type = M8EqType.LOWCUT
project.eqs[0].mid.q = 0x80
project.eqs[0].high.eq_mode = M8EqMode.SIDE

# Frequency and gain span two bytes each; these properties combine them:
project.eqs[0].mid.frequency = 1000   # Hz
project.eqs[0].mid.gain_db = -3.5     # dB
```

Slot layout (matching m8-file-parser's `songs.rs`):
- `eqs[0..127]` — instrument EQs, referenced by `instrument.associated_eq` and the EQM/EQI FX commands
- `eqs[128..131]` — the effect-section EQs and the global EQ; nothing references these by index
- `associated_eq >= 128` means "no EQ bound to this instrument"; the firmware writes `NO_EQ` (0x80), which is also the default for new instruments

## Scales

16 scale slots, each with 12 notes (C..B) that can be switched off or detuned:

```python
scale = project.scales[1]          # M8Scale('MAJOR', C=+0.00, D=+0.00, ...)
scale.notes[4].enabled = False     # drop E
scale.notes[7].cents = 50          # G up half a semitone
scale.enabled_bitmap = 0b101010110101   # or set every note at once
```

## Mixer and effects settings

```python
project = M8Project.initialise()

# Mixer — master, tracks, sends, DJ filter, limiter, OTT
project.mixer.master_volume = 0xC0
project.mixer.track_volumes[0] = 0xE0     # 8 tracks, list-style indexing
project.mixer.chorus_volume = 0x40
project.mixer.dj_filter = 0xA0
project.mixer.dj_filter_type = 1
project.mixer.limiter_attack = 0x20    # firmware 6.0+
project.mixer.ott_level = 0x80          # firmware 6.2+

# Analog input is stereo by default (analog_mode = 0xFF), using the
# analog_l_* fields only. Any other analog_mode value switches to dual mono,
# and that byte is then the right channel's volume:
project.mixer.analog_l_volume = 0xC0
project.mixer.analog_mode = 0xA0          # dual mono, right volume 0xA0
project.mixer.analog_r_reverb_send = 0x40

# Effects — chorus / delay / reverb knobs + v6.2 shimmer & OTT shaping
project.effects.chorus_mod_depth = 0x40
project.effects.delay_feedback   = 0xA0
project.effects.reverb_size      = 0xC0
project.effects.reverb_shimmer   = 0x30  # firmware 6.2+
from m8.api.settings import M8MfxKind
project.effects.mfx_kind = M8MfxKind.COMB  # firmware 6.6+

# Grooves — 16 timing steps each, plus tick resolution (firmware 6.5+)
from m8.api.groove import M8GroovePPQN
project.grooves[1][0] = 0x0C
project.grooves[1].ppqn = M8GroovePPQN.PPQN_96

# Bookmarks — per song step (bitmask by track) and per row (colour, 6.6+)
project.song[0].set_bookmark(3)           # bookmark track 4 on row 00
project.song[0].is_bookmarked(3)          # True
project.song[8].row_bookmark = 0x05

# MIDI — sync, transport, per-track input routing
project.midi.receive_sync = 1
project.midi.send_transport = 2
project.midi.track_input_channels[0] = 5        # track 0 records from MIDI ch 5
project.midi.track_input_instruments[0] = 8     # ...fires instrument slot 8

# Musical key (used by SCG / scale-global FX) — top-level on M8Project
# because its byte sits at file offset 187, separate from the contiguous
# metadata block.
project.key = 7  # root note G (C = 0)
```

## Cross-project remapping

Copy chains, instruments, tables, or EQs from one project into another
without ID collisions. The remapper walks the reference graph (chain →
phrase → instrument → table → EQ), allocates collision-free destination
slots, and copies the bytes with every reference rewritten.

```python
from m8.api.project import M8Project
from m8.api.remapper import Remapper

src = M8Project.read_from_file("source.m8s")
dst = M8Project.read_from_file("destination.m8s")

# Move chain 3 (and all its transitive dependencies) into dst
r = Remapper(src, dst, chains={3})
print(r.mappings.total(), "slots will move")
print(r.remap.chains)         # e.g. {3: 5} — chain 3 lands at chain 5 in dst
r.apply()

# Place the moved chain in dst's song matrix
dst.song[0][0] = r.remap.out_chain(3)
dst.write_to_file("merged.m8s")
```

What gets rewritten automatically:
- `chain.step.phrase` → new phrase slot
- `phrase.step.instrument` → new instrument slot
- `phrase/table.step.fx[j].value` when key is INS/NXT/TBL/TBX/EQM/EQI
- `instrument.associated_eq` → new EQ slot

References to slots **not** in the move set are preserved literally —
the caller is responsible for ensuring those slots exist (and mean what
they should) in the destination.

For the simple "import this chain" case there's a one-line helper:

```python
from m8.api.remapper import move_chains
remap = move_chains(src, dst, {3})
dst.song[0][0] = remap.out_chain(3)
```

See `demos/remap_merge.py` for a runnable example merging a drum kit and
a bass line into a single project.

## Renumbering schemes (house convention: `m8.conventions`)

Tidy a project's own chain and phrase numbering. A scheme computes where
everything should go; `normalise()` moves it there, rewriting every
reference and blanking the vacated slots.

```python
from m8.conventions.schemes import column_scheme, compact_scheme, normalise

normalise(project, compact_scheme(project))            # 00, 01, 02, ...
normalise(project, column_scheme(project))             # track 1 at 10, track 2 at 20, ...
normalise(project, column_scheme(project, base=0x00))  # track 1 at 00, track 2 at 10, ...
```

- Numbering follows first use, walking the song a track at a time.
- In the column schemes a track that outgrows its 16 slots continues
  0x80 higher (10 → 90, 20 → A0, 80 → 00). Past those two blocks it borrows
  slots no other track is using, walking up from the block after its own
  (track 7: 80, 90, ...); tracks fill their own blocks first, so a borrower
  never takes a slot another track needs. `NoFreeSlotError` only if none are left.
- Slot `FE` (`schemes.SILENT`) is reserved as the deliberately silent
  chain / rest phrase: never moved, never handed out, and cells or steps
  holding `FE` keep it. So the `F0` block has 14 slots (a track's own two blocks hold 30 there). (Only `m8.conventions` treats `FE` this way; `m8.api` treats it as an ordinary slot.)
- A chain or phrase shared between tracks stays one slot, in the first
  track's block.
- Chains and phrases with content that the song never reaches are kept
  (after the used ones in `compact_scheme`, in the top free slots in
  `column_scheme`).
- Instruments, tables and EQs keep their slots.

See `demos/normalise_song.py`.

### Analysing and rationalising a song

`m8.conventions` also holds the rest of the house rules (instruments as
slots with EQ N owned by instrument N, modulators in a fixed order, relative
sampler paths, transpose off, orphans and duplicates removed):

```
python -m m8.conventions.analyse     SONG.m8s [--bundle DIR]        # read-only report
python -m m8.conventions.rationalise SONG.m8s [--card CARD] [--order 3,5,x,9,20] [--fix-transpose]
python -m m8.conventions.rationalise SONG.m8s --card CARD --apply   # backup copy, guarded replace
python -m m8.conventions.rationalise SONG.m8s --scheme 00 --voices 1,2,3,7,5,6,4,8   # 00/10/20 numbering, swap voices 4 and 7
```

The rationalise run is a dry run unless `--out FILE` or `--apply` is given,
verifies that resolved playback (`m8.api.playback.song_playback`) is
unchanged, and refuses rather than guess (a track over capacity, a Trig
modulator that would change target, a bad `--order`).

## Validation

`M8Project.validate()` checks structural invariants — section counts and
per-item byte ranges. Pass `deep=True` to also catch references that
resolve but point at nothing useful: a song cell pointing at an empty
chain, a chain step pointing at an empty phrase, a phrase step pointing
at an unpopulated instrument slot.

```python
project.validate()                     # counts + byte ranges (raises ValueError)
project.validate(deep=True)            # + referential integrity (raises ValueError)
problems = project.check_references()  # same check, non-raising — returns a list of strings
```

The underlying `is_empty()` / `is_concrete()` predicates are public too,
for anyone walking references by hand:

```python
project.chains[3].is_empty()        # True if every step's phrase ref is empty
project.phrases[3].is_empty()       # True if every step is unprogrammed
project.instruments.is_concrete(5)  # True if slot 5 holds a real instrument
```

## FX commands

Phrases carry per-step FX tuples. Enum classes provide readable names:

```python
from m8.api.fx import M8FXTuple, M8SequenceFX, M8SamplerFX

step = M8PhraseStep(note=M8Note.C_4, velocity=0x6F, instrument=0x00)
step.fx[0] = M8FXTuple(key=M8SequenceFX.RET, value=0x40)  # Retrigger
step.fx[1] = M8FXTuple(key=M8SamplerFX.LEN, value=0xC0)   # Sample length
```

Available FX groups:
- `M8SequenceFX` — global timing/control (ARP, RET, HOP, KIL, TPO, …)
- `M8SamplerFX` — sampler-only (VOL, PIT, PLY, CUT, SLI, …)
- `M8ModulatorFX` — per-slot mod params (EA1–EA4, AT1–AT4, …)
- `M8MixerFX` — firmware 6.2 mixer/voice (VMV, XMM, XRH, OTT, …)

## Notes

`M8Note` is generated for C-1 through G-11:

```python
M8Note.C_4   # 36 (0x24)
M8Note.CS_4  # 37 (C♯4)
M8Note.G_11  # 127
```

M8's byte-0 origin is C1, so middle C = 36.

## Audio helpers

```python
# Chain multiple samples into one sliced WAV
from m8.tools.chain_builder import ChainBuilder
builder = ChainBuilder(slice_duration_ms=500, fade_ms=5, frame_rate=44100)
wav_data, slice_mapping = builder.build_chain(["kick.wav", "snare.wav", "hat.wav"])

# Add slice points to an existing WAV
from m8.tools.wav_slicer import WAVSlicer
slicer = WAVSlicer()
sliced = slicer.add_slice_points(wav_data, slice_points=[0, 22050, 44100, 66150])
```

## Demos

Runnable scripts under `demos/` produce `.m8s` files in `tmp/demos/`. Each demo demonstrates one library feature:

| Demo | Demonstrates |
|---|---|
| `demos/acid_303_wavsynth.py` | Wavsynth + iterating over instrument slots (16 shape variations) |
| `demos/acid_303_midi.py` | MIDIOut to monophonic external synth with OFF-note insertion |
| `demos/acid_909_sampler.py` | Sampler basics — multi-instrument drum kit |
| `demos/acid_909_chain.py` | Sample chain slicing |
| `demos/acid_909_midi.py` | MIDIOut drum kit (multi-channel) |
| `demos/euclid_sampler.py` | Bjorklund Euclidean rhythms |
| `demos/chords_synth.py` | Macrosynth + modulators + 3-voice polyphony |
| `demos/hypersynth_chords.py` | HyperSynth chord matrix + CRD chord switching |
| `demos/remap_merge.py` | Cross-project remapper — merge two source projects into one |
| `demos/normalise_song.py` | Renumbering schemes — compact, 10/20/30, 00/10/20 |

Run a demo:

```bash
# Sample-based demos need samples first
PYTHONPATH=. python demos/utils/download_erica_pico_samples.py

PYTHONPATH=. python demos/acid_909_sampler.py
PYTHONPATH=. python demos/chords_synth.py
```

### Shipping demos to the M8

`tools/sync.py` covers the whole loop. Run with no args for status:

```bash
python tools/sync.py                       # status: local vs remote
python tools/sync.py push                  # copy all to /Volumes/M8/...
python tools/sync.py push acid-303         # filter by substring
python tools/sync.py push --test           # use tmp/virtual-m8/ for dry runs
python tools/sync.py clean local           # remove tmp/demos/
python tools/sync.py clean remote          # remove /Volumes/M8/Songs/pym8-demos/
```

`-f` skips per-item prompts. Non-interactive stdin auto-confirms.

## Project layout

```
m8/
├── api/
│   ├── project.py        # M8Project — top-level container
│   ├── instrument.py     # M8Instrument base + M8Instruments collection
│   ├── instrument_file.py # M8InstrumentFile — .m8i read/write (instrument + table + EQ)
│   ├── fields.py         # ByteField / BytesField / StringField descriptors
│   ├── modulator.py      # 6 modulator subclasses + M8Modulators
│   ├── eq.py             # M8EqBand / M8Eq / M8Eqs (3-band parametric)
│   ├── settings.py       # M8MixerSettings / M8EffectsSettings
│   ├── midi_settings.py  # M8MidiSettings (sync, transport, track input)
│   ├── table.py          # M8TableStep / M8Table / M8Tables (256 × 16-step)
│   ├── midi_mapping.py   # M8MidiMapping / M8MidiMappings (128 CC routings)
│   ├── groove.py         # M8Groove / M8Grooves (32 timing curves)
│   ├── scale.py          # M8Scale / M8Scales (16 microtonal tuning maps)
│   ├── remapper.py       # Cross-project reference walker, allocator, applier
│   ├── playback.py       # Resolved playback of a song (for before/after comparison)
│   ├── phrase.py         # M8Phrase / M8PhraseStep / M8Note
│   ├── chain.py          # M8Chain / M8ChainStep
│   ├── song.py           # M8SongMatrix (256 rows × 8 tracks)
│   ├── fx.py             # FX tuples + Sequence/Sampler/Mixer/Modulator FX enums
│   ├── metadata.py       # M8Metadata
│   ├── version.py        # M8Version + ordered comparison
│   └── instruments/
│       ├── wavsynth.py    # M8Wavsynth          (type 0)
│       ├── macrosynth.py  # M8Macrosynth        (type 1)
│       ├── sampler.py     # M8Sampler           (type 2)
│       ├── midiout.py     # M8MIDIOut           (type 3) — 10 MIDI CC slots
│       ├── fmsynth.py     # M8FMSynth           (type 4)
│       ├── hypersynth.py  # M8HyperSynth        (type 5) — chord matrix
│       └── external.py    # M8External          (type 6) — audio in + 4 CC slots
├── conventions/          # House conventions; m8/api never imports this
│   ├── schemes.py        # Chain/phrase numbering schemes + normalise()
│   ├── layout.py         # Instrument / modulator / sampler / EQ layout rules
│   ├── analyse.py        # Read-only report
│   └── rationalise.py    # Tidy + verify a song
├── tools/
│   ├── chain_builder.py  # Sliced sample chain WAV builder
│   └── wav_slicer.py     # WAV slice-point writer
└── templates/            # TEMPLATE-6-6-2.m8s — bundled firmware-6.6.2 starting point

demos/                    # Runnable scripts by category
tests/                    # Mirrors m8/ layout — unittest
tools/sync.py             # Unified push / clean / status for demos
tools/backup.py           # Mirror + snapshot the card's own songs and packs
tools/songs.py            # Move bundles between categories; bundle loose projects
```

## Development

Run all tests with the stdlib runner:

```bash
python -m unittest discover -s tests -p '*.py'
```

Tests use `unittest` (not pytest). Each test file mirrors the module it covers; cross-cutting per-type tests live in `tests/api/instruments.py` and `tests/api/modulator.py`.

## File format references

- **[m8-file-parser](https://github.com/Twinside/m8-file-parser)** (Rust) — authoritative spec. Offsets, FX command codes, instrument layouts, version-conditional reads. pym8 is a port of this.
- **[m8-js](https://github.com/whitlockjc/m8-js)** — JavaScript implementation. Useful for enum lookups, but it targets firmware 4.0 and is not maintained — don't take binary offsets from it.
- **[m8-files](https://github.com/AlexCharlton/m8-files)** — older Rust parser; predecessor of m8-file-parser.
- **[Dirtywave M8](https://dirtywave.com/products/m8-tracker)** — official hardware.

## License

MIT.

## Credits

Created by jhw (justin.worrall@gmail.com). Heavily indebted to [Twinside](https://github.com/Twinside) for m8-file-parser, [whitlockjc](https://github.com/whitlockjc) for m8-js, [AlexCharlton](https://github.com/AlexCharlton) for m8-files, and [Dirtywave](https://dirtywave.com/) for the M8 itself.
