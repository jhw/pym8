# pym8 — agent guide

Python port of [m8-file-parser](https://github.com/Twinside/m8-file-parser) (Rust). Reads, writes, and manipulates Dirtywave M8 tracker files (`.m8s` projects, `.m8i` single-instrument exports). Target firmware **6.0+**, modelled up to the **6.6** layout (the bundled template is 6.6.2).

## Code philosophy

- **No backwards compatibility shims.** When refactoring, delete the old code. No `_old`/`_legacy` suffixes, no `# deprecated` markers, no re-exports of moved modules.
- **Simple and focused.** Implement what the task needs; don't speculate on future requirements. Three similar lines beats a premature abstraction.
- **Match the binary spec.** When in doubt about an offset, enum value, or layout, verify against `../m8-file-parser/src/`. That Rust crate is the authoritative reference.

## Architecture

- **Core library:** `m8/api/` — `project.py` (top-level), `instrument.py` (base), `instrument_file.py` (`.m8i`), `instruments/` (one file per type), `modulator.py`, `phrase.py`, `chain.py`, `song.py`, `fx.py`, `version.py`, `fields.py`, `remapper.py` (cross-project moves, `renumber`), `playback.py` (resolved playback: what each song cell actually plays, instrument/table/EQ references replaced by caller-supplied keys, for before/after comparisons).
- **Audio tools:** `m8/tools/` — `chain_builder.py` (sample-chain WAV processing), `wav_slicer.py` (slice-point metadata).
- **House conventions:** `m8/conventions/` — everything that encodes the owner's own habits rather than the M8 format: `schemes.py` (chain/phrase numbering: compact, 10/20/30, 00/10/20, built on `renumber`; reserves phrase `0xFE` and chains `0xF0`-`0xFE`), `blanks.py` (blank chains, numbered by length), `layout.py` (instrument slot layout, modulator order, sampler rules, EQ ownership), `analyse.py` (read-only report, `python -m m8.conventions.analyse`), `rationalise.py` (tidy a song and verify it, `python -m m8.conventions.rationalise`). **`m8/api` and `m8/tools` must never import `m8.conventions`** (enforced by `tests/conventions/isolation.py`, which also forbids a `0xFE` constant in `m8/api`). The shared `SILENT = 0xFE` lives in `m8/conventions/__init__.py`. New convention code goes here, never into `m8/api`.
- **Demos:** `demos/<flavor>.py` — flat, one file per demo, runnable scripts that produce `.m8s` files in `tmp/demos/<flavor>/`.
- **Sync to device:** `tools/sync.py` — one CLI with `status` / `push` / `clean local` / `clean remote` subcommands.
- **Card housekeeping:** `tools/backup.py` (mirror `Songs/wol` and `Samples/Packs/wol` to a backup folder, with snapshots) and `tools/songs.py` (`move` bundles between covers/mashups/sketches, `bundle` loose projects). They encode one card layout, so they are CLI-only scripts outside `m8/`; tests load them via importlib (`tests/tools/`).

### Descriptors are the default for every fixed-layout binary record

Instrument parameters, modulator parameters, and the sequence-data records (`M8ChainStep`, `M8PhraseStep`, `M8FXTuple`) are all declared as **`ByteField`** / **`StringField`** descriptors (see `m8/api/fields.py`). The descriptor *is* the source of truth for offset, default, valid range, and enum binding. The underlying `_data` bytearray stays as the buffer — descriptors are a typed view.

```python
class M8Wavsynth(M8Instrument):
    TYPE_ID = M8InstrumentType.WAVSYNTH
    shape  = ByteField(18, enum=M8WavShape)
    cutoff = ByteField(24, default=0xFF)
    # ...

inst = M8Wavsynth(name="LEAD")
inst.shape = M8WavShape.SAW       # validated, enum-aware
inst.cutoff = 0x40                # range-checked
```

Modulators follow the same pattern with one subclass per type (`M8AHDModulator`, `M8LFOModulator`, etc.). **Changing a modulator's type means replacing the slot** — different types reinterpret bytes 2-5.

`to_dict()` / `from_dict()` walk the descriptor protocol generically; both always serialize enums by name. There is no `enum_mode` flag. Reading an enum-bound `ByteField` returns the enum member (an `IntEnum`, so int comparisons still work), or the plain int for a value outside the enum.

Records get `to_dict` / `from_dict` / `__repr__` by subclassing `M8Record` (`m8/api/fields.py`); records with extra structure (`fx`, `tempo`) extend those rather than replace them. Fixed runs of steps use `repr_steps` (non-empty steps only) and big slot collections use `repr_slots` (which slots are in use). **Every object reachable from a project prints as something readable** — `tests/api/project.py` checks that — because sessions explore this library by printing it. `M8Project.to_dict()` is the whole song as plain data.

**Model classes declare `__slots__`.** Every model class derives from `M8Strict` (`fields.py`) and must declare `__slots__` — `()` if it adds no instance attributes — or it's refused when defined. That's what makes a misspelt field (`mixer.analog_r_volume = …`) raise instead of silently never reaching the file. Fields and properties live on the class and need no slot; plain instance attributes (`_data`, `modulators`, `fx`) do.

**"Nothing here" values are defined once, in the module that owns them** — `EMPTY_PHRASE` (chain.py), `EMPTY_CHAIN` (song.py), `EMPTY_INSTRUMENT` / `EMPTY_NOTE` (phrase.py), `EMPTY_KEY` (fx.py), `NO_EQ` (eq.py). Import them; never redefine one locally. A remapper-local `NO_EQ = 0xFF` that disagreed with the firmware's 0x80 caused a real bug.

Empty instrument slots stay `M8Block`s rather than `None`: the firmware leaves bytes in empty slots, and the block is what makes them round-trip.

**Don't hand-roll a new fixed-layout record with manual `@property` getters/setters and bytearray slicing.** That was the old style (`phrase.py`/`chain.py`/`fx.py` used it before a refactor unified them onto descriptors); a plain bytearray-backed class with per-field properties is the anti-pattern here, not the norm.

### Two MIDI-ish instrument types — don't confuse them

- **`M8MIDIOut` (type 3)** — pure MIDI output to external gear. 10 CC slots (CCA–CCJ). Port enum is `MIDI_USB | MIDI | USB | INTERNAL`. **This is what MIDI demos use.**
- **`M8External` (type 6)** — audio-input routing with 4 CC slots. Has filter/amp/sends. Use this when you want external audio through M8 effects.

All seven instrument types in `M8InstrumentType` have a concrete subclass. The
"unsupported instrument type" warning path in `M8Instruments.read()` still
exists for future format additions — keep it.

`M8HyperSynth` is the one instrument with a sub-record beyond the standard 215
bytes worth modelling: the 16-row chord matrix at offset 87. It's stored as a
separate Python attribute (`chords`, a `M8HyperSynthChords` list) and merged
into the byte buffer at write time — same pattern as `modulators` at offset 63.
If a future instrument adds another structured sub-record, follow this pattern
rather than trying to express it via descriptors. The project-level analogue is
data stored in a separate file block but owned by another object: song/row
bookmarks live on `M8SongRow`, groove PPQN on `M8Groove`, and `M8Project`
reads/writes their blocks explicitly (like the `key` byte).

## Testing

Tests live in `tests/`, mirroring the `m8/` layout. Use `unittest` (not pytest — there's no pytest dependency). Each test file is named after the module it tests (`tests/api/wavsynth.py`, not `test_wavsynth.py`).

Run the whole suite:

```bash
python -m unittest discover -s tests -p '*.py'
```

Cross-cutting per-type assertions live in `tests/api/instruments.py` (every instrument type passes the same fixture) and `tests/api/modulator.py` (every modulator subclass passes the same fixture). Per-type quirks live in their own file. Avoid duplicating cross-cutting tests when adding a new instrument or modulator type — just add a row to the fixture.

## Demos

Demos are runnable scripts under `demos/`. They produce `.m8s` files in `tmp/demos/<flavor>/`. Pass `PYTHONPATH=.` if running directly:

```bash
PYTHONPATH=. python demos/acid_303_wavsynth.py
```

After generating, ship to a connected M8 with:

```bash
python tools/sync.py status   # see what's local vs remote
python tools/sync.py push     # copy tmp/demos → /Volumes/M8/Songs/pym8-demos/
```

Pass `--test` to operate on `tmp/virtual-m8/` instead of `/Volumes/M8/`.

## M8 file format notes

- Binary, little-endian, mostly unsigned 8-bit fields. Tempo is float32. Strings are null-padded (some are 0xFF-tolerant).
- Every top-level section is parsed and editable: metadata, MIDI settings, mixer settings, grooves, song matrix, chains, phrases, tables, instruments, effects settings, MIDI mappings, scales, EQs. The `.m8c` theme file format (separate from `.m8s`/`.m8i`) is the one thing pym8 doesn't touch at all — see `docs/out-of-scope.md`.
- Instruments are 215 bytes each; modulators sit at offset 63 within an instrument block, in both `.m8s` and `.m8i` files. Only pre-3.0 firmware `.m8i` files differ (untyped AHD/AHD/LFO/LFO at offset 61, LFO bytes reordered) — `M8InstrumentFile` picks the layout by file version. An `.m8i` is header + version + instrument + 128-byte table + optional 18-byte EQ (357 or 375 bytes).
- Pre-6.0 layouts (the v4.0/v4.1 conditional offsets in `m8-file-parser/src/songs.rs`, 32-EQ files, etc.) are out of scope — see `docs/out-of-scope.md`.
- Later firmware appends blocks after the EQs, so file length varies: 6.0–6.4 end at the EQs (112294 bytes), 6.5 adds groove PPQN (112326), 6.6 adds row bookmarks (112582). `M8Project` reads/writes each block only when both the version and the buffer length say it's there — never grow a file. Song-step bookmarks (0x1A97E) sit between MIDI mappings and scales in every layout.
