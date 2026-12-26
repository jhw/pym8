# m8/conventions/analyse.py
"""Read-only report on a song, measured against the house conventions.

    python -m m8.conventions.analyse SONG.m8s [--bundle DIR]

`--bundle` is the folder holding the song's own `Samples/` (default: the
song's folder when it is named after the song). Nothing is ever written.
"""
import argparse
import os
import sys

from m8.api.chain import EMPTY_PHRASE
from m8.api.project import M8Project
from m8.api.remapper import NoFreeSlotError, walk_song
from m8.api.song import COL_COUNT, EMPTY_CHAIN
from m8.conventions import SILENT, layout
from m8.conventions.schemes import column_scheme, song_usage

_NOTE = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _note(value):
    if value == 255:
        return ".."
    if value == 0x80:
        return "OFF"
    return f"{_NOTE[value % 12]}{value // 12 + 1}"


def _hex(slots):
    return [f"{s:02X}" for s in slots]


def _moves(mapping):
    return " ".join(f"{a:02X}->{b:02X}" for a, b in sorted(mapping.items()) if a != b) or "(none)"


def analyse(project, bundle_dir=None):
    """The report as a list of lines."""
    out = []
    add = out.append
    chains_used, phrases_used = layout.reachable(project)
    chain_owner, phrase_owner, orphan_chains, orphan_phrases = song_usage(project)

    add("== validate / check_references")
    try:
        add(f"validate: {project.validate()}")
    except Exception as e:                                   # report, never raise
        add(f"validate error: {e}")
    refs = project.check_references()
    add(f"check_references: {len(refs)} item(s)" + ("" if all("empty" in r for r in refs) else "  <-- NOT all 'empty' rests"))
    for r in refs:
        if "empty" not in r:
            add(f"   {r}")

    add("")
    add(f"== chains reachable: {_hex(sorted(chains_used))}")
    add(f"   orphan (content, never reached): {_hex(orphan_chains)}")
    for c in sorted(chains_used):
        steps = " ".join(
            f"[{i}]ph{s.phrase:02X}" + ("" if s.transpose == 0 else f"{(s.transpose if s.transpose < 128 else s.transpose - 256):+d}")
            for i, s in enumerate(project.chains[c]) if s.phrase != EMPTY_PHRASE)
        add(f"   chain {c:02X}: {steps or '(empty)'}")
    add(f"== phrases reachable: {len(phrases_used)}")
    add(f"   orphan (content, never reached): {_hex(orphan_phrases)}")
    for p in sorted(phrases_used):
        steps = project.phrases[p]
        notes = " ".join(_note(s.note) for s in steps)
        ins = sorted({s.instrument for s in steps if s.instrument != 255})
        add(f"   phrase {p:02X}: ins={ins} {notes}")

    add("")
    phrase_dups, chain_dups = layout.duplicates(project)
    add(f"== identical phrases (same track): {[_hex(g) for g in phrase_dups] or 'none'}")
    add(f"== identical chains  (same track): {[_hex(g) for g in chain_dups] or 'none'}")

    add("")
    add("== usage by song column")
    for col in range(COL_COUNT):
        cs = sorted({row[col] for row in project.song} - {EMPTY_CHAIN})
        ps = sorted({s.phrase for c in cs if c != SILENT for s in project.chains[c]} - {EMPTY_PHRASE, SILENT})
        add(f"   col{col + 1} (track 0x{(col + 1) * 16:02X}): chains {_hex(cs)} phrases {_hex(ps)}")

    add("")
    add("== PLAN: column_scheme(base=0x10) = 10/20/30 (first use per track, +0x80 overflow, phrase FE and chains F0-FE reserved)")
    try:
        remap = column_scheme(project, base=0x10)
    except NoFreeSlotError as e:
        add(f"   CANNOT PLACE: {e} -> stop and ask (a track is over its capacity)")
    else:
        add(f"   chain moves : {_moves(remap.chains)}")
        add(f"   phrase moves: {_moves(remap.phrases)}")
        if orphan_chains or orphan_phrases:
            add("   WARNING: orphans present; the scheme parks them in the highest free slots. "
                "Clear orphans and merge duplicates first (rationalise does), then re-read the plan.")
        if all(a == b for a, b in {**remap.chains, **remap.phrases}.items()):
            add("   -> numbering already clean")

    add("")
    lay = layout.instrument_layout(project)
    add("== instruments")
    add(f"   active: {_hex(lay.active)}")
    add(f"   parked: {_hex(lay.parked)}")
    add(f"   layout conformant (active from 0, one empty slot, parked after): {lay.conformant}")
    for i in layout.concrete_instruments(project):
        ins = project.instruments[i]
        sample = getattr(ins, "sample_path", None)
        add(f"   ins {i:02X}: {type(ins).__name__[2:]:10s} name={ins.name!r:16} sample={sample!r} "
            f"transpose={ins.transpose} eq={ins.associated_eq}")
    wrong_eq = layout.eq_ownership_problems(project)
    add(f"   instruments not owning their EQ: {_hex(wrong_eq) or 'none'}")
    defaults = layout.default_modulators(project)
    bad_mods = {i: layout.modulator_problems(project.instruments[i], defaults)
                for i in layout.concrete_instruments(project) if hasattr(project.instruments[i], "modulators")}
    bad_mods = {f"{i:02X}": slots for i, slots in bad_mods.items() if slots}
    add(f"   modulators off-layout (instrument: slots): {bad_mods or 'none'}")
    problems = layout.sampler_problems(project)
    for slot, message in problems:
        add(f"   sampler {slot:02X}: {message}")
    if not problems:
        add("   samplers: transpose and paths fine")
    if bundle_dir:
        add(f"   unreferenced files in {bundle_dir}/Samples: {layout.unreferenced_samples(project, bundle_dir) or 'none'}")

    add("")
    add(f"== song page: patches (row spans) {layout.patches(project)}")
    for r, row in enumerate(project.song):
        cells = [row[c] for c in range(COL_COUNT)]
        if any(x != EMPTY_CHAIN for x in cells):
            add(f"   row {r:3d}: " + " ".join("--" if x == EMPTY_CHAIN else f"{x:02X}" for x in cells))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("song")
    ap.add_argument("--bundle", help="folder holding the song's own Samples/")
    args = ap.parse_args(argv)
    bundle = args.bundle
    if bundle is None:
        folder = os.path.dirname(os.path.abspath(args.song))
        if os.path.basename(folder).lower() == os.path.splitext(os.path.basename(args.song))[0].lower():
            bundle = folder
    print("\n".join(analyse(M8Project.read_from_file(args.song), bundle)))


if __name__ == "__main__":
    main()
