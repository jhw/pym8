# m8/conventions/rationalise.py
"""Verified cleanup of a song to the house conventions.

    python -m m8.conventions.rationalise SONG.m8s [--bundle DIR] [--card ROOT]
        [--order 0,1,x,2] [--fix-transpose] [--scheme 10|00]
        [--voices 1,2,3,7,5,6,4,8] [--out FILE | --apply]

Dry run by default: the whole pipeline and every check run in memory and
nothing is written. `--out FILE` writes the result to a new file;
`--apply` replaces SONG.m8s in place, after saving the current file to
`<bundle>/Backup/<NAME>/<NAME>_<UTC stamp>.m8s` and refusing if the song
changed since it was read.

What it does, in order, always arrangement-preserving:

1. clears orphan chains and phrases (content the song never reaches), and
   points every blank chain on the song page at F0-FE by length (F1 = 1
   step, F8 = 8, FC = 12, FE = 16), moving any chain with content out of F0-FE;
2. merges identical phrases / chains owned by the same track;
3. rewrites sampler paths to the song's own `Samples/` (copying a sample in
   from `--card` when it lives elsewhere), and with `--fix-transpose`
   switches transpose off on samplers that play at most one pitch;
4. compacts modulators (envelopes 1-2, LFOs 3-4, off slots at the default);
5. re-slots instruments: active block from 0, one empty slot, parked block;
   tables and EQs follow, and each instrument owns the EQ with its number
   (`--order` lists old slots in their new order, `x` marking the empty slot);
6. renumbers chains and phrases with `column_scheme`: 10/20/30 by default,
   or 00/10/20 with `--scheme 00`.

`--voices` first rearranges the song page: the list gives, for each new voice
1-8, the old voice whose song column and mixer track volume move there
(`1,2,3,7,5,6,4,8` swaps voices 4 and 7). Blanks, blank chains and patches move with
their column; chain and phrase contents are untouched.

An instrument with no EQ assigned gets its own EQ at the default values.
It refuses (changing nothing) when a track needs more slots than its two
blocks hold, or when the result fails a check. Instruments are never deleted or merged.
"""
import argparse
import json
import os
import shutil
import sys
import time

from m8.api.chain import M8Chain
from m8.api.modulator import M8TrigModulator
from m8.api.phrase import M8Phrase
from m8.api.playback import song_playback
from m8.api.project import OFFSETS, M8Project
from m8.api.remapper import NoFreeSlotError, Remapping, renumber, walk_song
from m8.api.song import COL_COUNT, EMPTY_CHAIN
from m8.api.table import M8Table
from m8.conventions import SILENT, layout
from m8.conventions.blanks import (blank_problems, canonicalise_blanks, is_blank_chain,
                                   is_reserved_blank, uneven_rows)
from m8.conventions.schemes import column_scheme, normalise, song_usage

EQ_GLOBAL_START = 128            # EQ slots 128-131 are not per-instrument: never touched
CHANGEABLE_SECTIONS = {"song", "chains", "phrases", "tables", "instruments", "eqs"}


class Refusal(Exception):
    """The song cannot be cleaned up safely; nothing was changed."""


# ------------------------------------------------------------------ stages

def clear_orphans(project):
    """Blank chains and phrases with content that the song never reaches."""
    _, _, orphan_chains, orphan_phrases = song_usage(project)
    for chain in orphan_chains:
        project.chains[chain] = M8Chain()
    for phrase in orphan_phrases:
        project.phrases[phrase] = M8Phrase()
    return orphan_chains, orphan_phrases


def merge_duplicates(project):
    """Merge identical phrases, then identical chains, within each track.

    The lowest slot is kept, every reference is repointed and the others
    are blanked. Returns [(kind, kept, dropped), ...].
    """
    merged = []
    phrase_groups, _ = layout.duplicates(project)
    for group in phrase_groups:
        kept = group[0]
        for dropped in group[1:]:
            for chain in project.chains:
                for step in chain:
                    if step.phrase == dropped:
                        step.phrase = kept
            project.phrases[dropped] = M8Phrase()
            merged.append(("phrase", kept, dropped))
    _, chain_groups = layout.duplicates(project)
    for group in chain_groups:
        kept = group[0]
        for dropped in group[1:]:
            for row in project.song:
                for col in range(COL_COUNT):
                    if row[col] == dropped:
                        row[col] = kept
            project.chains[dropped] = M8Chain()
            merged.append(("chain", kept, dropped))
    return merged


def instrument_map(project, order=None):
    """{old slot: new slot} for the active / empty / parked layout.

    `order` lists old slots in their new order with "x" for the one empty
    slot; by default the active instruments, then (when any are parked)
    the empty slot and the parked ones, each keeping their relative order.
    """
    concrete = layout.concrete_instruments(project)
    reach = set(walk_song(project).instruments)
    active = [i for i in concrete if i in reach]
    parked = [i for i in concrete if i not in reach]
    if order is None:
        order = active + (["x"] + parked if parked else [])
    mapping, separator = {}, None
    for position, token in enumerate(order):
        if token == "x":
            separator = position
        else:
            mapping[token] = position
    if sorted(mapping) != concrete or len(mapping) != len([t for t in order if t != "x"]):
        raise Refusal(f"--order must list each existing instrument exactly once: {concrete}")
    if separator is None and parked:
        raise Refusal("--order needs an 'x' empty slot between the active and parked instruments")
    if separator is not None and (separator != len(active) or not parked):
        raise Refusal("the 'x' empty slot must follow the active instruments and precede parked ones (and only then)")
    if any(mapping[i] >= len(active) for i in active) or any(mapping[i] <= len(active) for i in parked):
        raise Refusal("--order must put every active instrument before the empty slot and parked ones after it")
    return mapping


def default_eq_of(project):
    """The project's default EQ: the most common one among the instrument EQ slots."""
    counts = {}
    for i in range(EQ_GLOBAL_START):
        raw = bytes(project.eqs[i].write())
        counts[raw] = counts.get(raw, 0) + 1
    best = max(counts, key=counts.get)
    return next(project.eqs[i] for i in range(EQ_GLOBAL_START) if bytes(project.eqs[i].write()) == best)


def reslot_instruments(project, mapping):
    """Move instruments (with their tables and EQs) per `mapping`; give each its own EQ."""
    before = project.clone()
    moved = {old: new for old, new in mapping.items() if old != new}
    for slot in mapping:
        for modulator in getattr(before.instruments[slot], "modulators", []):
            if (isinstance(modulator, M8TrigModulator) and modulator.destination != 0
                    and modulator.src not in mapping and modulator.src in set(mapping.values())):
                raise Refusal(f"instrument {slot:02X} has a Trig modulator following empty slot "
                              f"{modulator.src:02X}, which would hold an instrument afterwards; stop and ask")
    if moved:
        renumber(project, Remapping(instruments=dict(moved), eqs=dict(moved)))   # tables follow instruments
        for slot in set(moved) - set(moved.values()):
            project.instruments.clear_slot(slot)
            project.tables[slot] = M8Table()
        for slot in layout.concrete_instruments(project):
            for modulator in getattr(project.instruments[slot], "modulators", []):
                if isinstance(modulator, M8TrigModulator) and modulator.src in mapping:
                    modulator.src = mapping[modulator.src]
    default_eq = default_eq_of(before)
    for old, new in mapping.items():
        linked = before.instruments[old].associated_eq
        source = before.eqs[linked] if linked < EQ_GLOBAL_START else default_eq   # NO_EQ: the default EQ
        project.eqs[new] = source.clone()
        project.instruments[new].associated_eq = new
    for slot in range(EQ_GLOBAL_START):
        if slot not in mapping.values():
            project.eqs[slot] = default_eq.clone()


def column_permutation(voices):
    """0-based list `perm` from 1-based `voices`: new column i holds old column perm[i]."""
    perm = [v - 1 for v in voices]
    if sorted(perm) != list(range(COL_COUNT)):
        raise Refusal(f"--voices must list each voice 1-{COL_COUNT} exactly once, got {list(voices)}")
    return perm


def permute_columns(project, perm):
    """Move song columns (and the mixer track volumes that go with them) so new column i holds old column perm[i]."""
    for row in project.song:
        old = [row[c] for c in range(COL_COUNT)]
        for new_col, old_col in enumerate(perm):
            row[new_col] = old[old_col]
    volumes = list(project.mixer.track_volumes)
    project.mixer.track_volumes = [volumes[old_col] for old_col in perm]


def rationalise(old, *, order=None, path_fixes=None, fix_transpose=False, base=0x10, voices=None):
    """Return (new project, notes). `old` is not modified. Raises Refusal / NoFreeSlotError."""
    new = old.clone()
    notes = []
    if voices is not None:
        perm = column_permutation(voices)
        if perm != list(range(COL_COUNT)):
            permute_columns(new, perm)
            notes.append("voices rearranged: new voice -> old voice " + " ".join(f"{n + 1}->{o + 1}" for n, o in enumerate(perm) if n != o))
    orphan_chains, orphan_phrases = clear_orphans(new)
    notes.append(f"orphan chains cleared: {[f'{c:02X}' for c in orphan_chains]}")
    notes.append(f"orphan phrases cleared: {[f'{p:02X}' for p in orphan_phrases]}")
    try:
        repointed = canonicalise_blanks(new)
    except ValueError as e:
        raise Refusal(str(e))
    notes.append("blank chains renumbered by length: " + (" ".join(f"{a:02X}->{b:02X}" for a, b in sorted(repointed.items())) or "(none)"))
    for row, lengths in uneven_rows(new):
        notes.append(f"NOTE song row {row:02X} mixes chain lengths {lengths}")
    notes.append(f"duplicates merged: {[(k, f'{a:02X}', f'{b:02X}') for k, a, b in merge_duplicates(new)]}")

    pitches = layout.sampler_pitches(new)
    for slot in layout.samplers(new):
        ins = new.instruments[slot]
        if fix_transpose and ins.transpose and len(pitches.get(slot, ())) <= 1:
            ins.transpose = 0
            notes.append(f"sampler {slot:02X}: transpose switched off")
    for slot, path in (path_fixes or {}).items():
        new.instruments[slot].sample_path = path
        notes.append(f"sampler {slot:02X}: path -> {path}")

    defaults = layout.default_modulators(new)
    for slot in layout.concrete_instruments(new):
        ins = new.instruments[slot]
        if hasattr(ins, "modulators"):
            target = layout.compact_modulators(ins, defaults)
            changed = layout.modulator_problems(ins, defaults)
            if changed:
                for k in range(layout.MOD_COUNT):
                    ins.modulators[k] = target[k]
                notes.append(f"instrument {slot:02X}: modulator slots {changed} rewritten")

    mapping = instrument_map(new, order)
    reslot_instruments(new, mapping)
    notes.append(f"instrument moves: {{{', '.join(f'{o:02X}->{n:02X}' for o, n in mapping.items() if o != n)}}}")

    remap = column_scheme(new, base=base)
    notes.append("chain moves: " + (" ".join(f"{a:02X}->{b:02X}" for a, b in sorted(remap.chains.items()) if a != b) or "(none)"))
    notes.append("phrase moves: " + (" ".join(f"{a:02X}->{b:02X}" for a, b in sorted(remap.phrases.items()) if a != b) or "(none)"))
    normalise(new, remap)
    return new, notes


# ------------------------------------------------------------ verification

def _basename(path):
    return path.replace("\\", "/").split("/")[-1].lower()


def identity_key_for(default_eq_bytes):
    """An `instrument_key` for `song_playback`: instruments by what they are, not where they sit.

    Ignores the slot, the EQ link (the EQ's content counts; an instrument
    with no EQ counts as having the default EQ), a sample's folder and the
    position of modulators; a Trig modulator counts with the name of the
    instrument it follows.
    """
    return lambda project, slot: _identity(project, slot, default_eq_bytes)


def _identity(project, slot, default_eq_bytes):
    ins = project.instruments[slot]
    if not project.instruments.is_concrete(slot):
        return ("empty",)
    data = ins.to_dict()
    data.pop("modulators", None)
    params = data.get("params", {})
    params.pop("associated_eq", None)
    if params.get("sample_path"):
        params["sample_path"] = "Samples/" + _basename(params["sample_path"])
    active = []
    for modulator in getattr(ins, "modulators", []):
        if modulator.destination == 0:
            continue
        if isinstance(modulator, M8TrigModulator):
            clone = modulator.clone()
            clone.src = 0
            target = project.instruments[modulator.src] if modulator.src < len(project.instruments) else None
            active.append((bytes(clone.write()), getattr(target, "name", None)))
        else:
            active.append((bytes(modulator.write()), None))
    eq = bytes(project.eqs[ins.associated_eq].write()) if ins.associated_eq < EQ_GLOBAL_START else default_eq_bytes
    return (json.dumps(data, sort_keys=True, default=str), tuple(sorted(active, key=repr)),
            bytes(project.tables[slot].write()), eq)


def _blank(project, chain):
    """A chain that sounds like nothing: all blank phrases, or an empty F chain."""
    return is_blank_chain(project, chain) or is_reserved_blank(project, chain)


def _section(offset):
    name = "header"
    for key, start in sorted(OFFSETS.items(), key=lambda kv: kv[1]):
        if offset >= start:
            name = key
    return name


def verify(old, new, base=0x10, voices=None):
    """[(ok, message), ...] comparing `new` (re-parsed from its bytes) with `old`."""
    checks = []
    perm = column_permutation(voices) if voices is not None else list(range(COL_COUNT))

    def check(ok, message):
        checks.append((bool(ok), message))

    a, b = bytes(old.write()), bytes(new.write())
    check(len(a) == len(b), f"size unchanged ({len(b)})")
    check(new.validate() is None, "validate() clean")
    refs = new.check_references()
    check(len(refs) <= len(old.check_references()) and all("empty" in r for r in refs),
          f"reference problems: only FE/empty rests, not more than before ({len(refs)} vs {len(old.check_references())})")
    structure = [(r, c) for r in range(len(old.song)) for c in range(COL_COUNT)
                 if (old.song[r][perm[c]] == EMPTY_CHAIN) != (new.song[r][c] == EMPTY_CHAIN)
                 or (old.song[r][perm[c]] != EMPTY_CHAIN and new.song[r][c] != EMPTY_CHAIN
                     and _blank(old, old.song[r][perm[c]]) != _blank(new, new.song[r][c]))]
    check(not structure and layout.patches(old) == layout.patches(new),
          f"song page structure identical: blank cells, blank chains and patch spans {structure[:4]}")
    identity_key = identity_key_for(bytes(default_eq_of(old).write()))
    old_play = song_playback(old, instrument_key=identity_key)
    new_play = song_playback(new, instrument_key=identity_key)
    moved = {(r, c): old_play[(r, perm[c])] for r, c in new_play if (r, perm[c]) in old_play}
    wrong = [cell for cell in new_play if moved.get(cell) != new_play[cell]]
    check(len(moved) == len(new_play) == len(old_play) and not wrong,
          f"resolved playback identical in all {len(old_play)} cells" + (f" (voices rearranged {perm})" if voices is not None and perm != list(range(COL_COUNT)) else "") + f" {wrong[:4]}")
    check(bytes(old.phrases[SILENT].write()) == bytes(new.phrases[SILENT].write())
          and new.phrases[SILENT].is_empty(), "phrase FE blank and untouched")
    bad = blank_problems(new)
    check(not bad, f"F chains on the song page are blank and numbered by length {[f'{c:02X}' for c in bad]}")
    _, _, orphan_chains, orphan_phrases = song_usage(new)
    check(not orphan_chains and not orphan_phrases, "no orphan chains or phrases")
    check(layout.duplicates(new) == ([], []), "no identical phrases or chains within a track")
    remap = column_scheme(new, base=base)
    check(all(x == y for x, y in {**remap.chains, **remap.phrases}.items()), f"chains and phrases are numbered {'10/20/30' if base == 0x10 else '00/10/20'}")
    lay = layout.instrument_layout(new)
    check(lay.conformant, f"instrument layout: active {len(lay.active)} from slot 0, parked {len(lay.parked)} after one empty slot")
    check(not layout.eq_ownership_problems(new), "every instrument owns the EQ with its own number")
    defaults = layout.default_modulators(new)
    check(not [i for i in layout.concrete_instruments(new)
               if hasattr(new.instruments[i], "modulators") and layout.modulator_problems(new.instruments[i], defaults)],
          "modulators compact: envelopes 1-2, LFOs 3-4, off slots default")
    check(sorted([identity_key(old, i) for i in layout.concrete_instruments(old)], key=repr)
          == sorted([identity_key(new, i) for i in layout.concrete_instruments(new)], key=repr),
          "the same instruments, by identity, before and after (none added, lost or merged)")
    check(all(bytes(old.eqs[i].write()) == bytes(new.eqs[i].write()) for i in range(EQ_GLOBAL_START, len(old.eqs))),
          "EQ slots 128 and up untouched")
    sections = {_section(i) for i in range(min(len(a), len(b))) if a[i] != b[i]}
    allowed = CHANGEABLE_SECTIONS | ({"mixer"} if voices is not None and perm != list(range(COL_COUNT)) else set())
    check(sections <= allowed, f"byte changes confined to {sorted(allowed)} (saw {sorted(sections)})")
    return checks


# ----------------------------------------------------------------- samples

def resolve_samples(project, bundle_dir, card_root):
    """Plan sampler path fixes: (fixes {slot: path}, copies [(src, dst)], warnings)."""
    fixes, copies, warnings = {}, [], []
    folder = os.path.join(bundle_dir, layout.SAMPLES_DIR) if bundle_dir else None
    local = {f.lower(): f for f in os.listdir(folder) if not f.startswith("._")} if folder and os.path.isdir(folder) else {}
    for slot in layout.samplers(project):
        path = (project.instruments[slot].sample_path or "").strip()
        if not path or path.startswith(layout.SAMPLES_DIR + "/"):
            continue
        base = os.path.basename(path)
        if base.lower() in local:
            fixes[slot] = f"{layout.SAMPLES_DIR}/{local[base.lower()]}"
            continue
        source = os.path.join(card_root, path.lstrip("/")) if card_root else None
        if source and os.path.isfile(source) and folder:
            target = os.path.join(folder, base)
            if os.path.exists(target):
                warnings.append(f"sampler {slot:02X}: {target} exists and differs from {source}; resolve by hand")
                continue
            copies.append((source, target))
            fixes[slot] = f"{layout.SAMPLES_DIR}/{base}"
            local[base.lower()] = base
        else:
            warnings.append(f"sampler {slot:02X}: {path} not found in the bundle" + ("" if card_root else " (give --card to look on the card)"))
    return fixes, copies, warnings


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _same_file(a, b):
    return _read(a) == _read(b)


def _copy_samples(copies):
    for source, target in copies:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source, target)
        if not _same_file(source, target):
            raise Refusal(f"copy of {source} differs from the original")


def _apply(src, original_bytes, new_bytes, bundle_dir):
    """Back up SRC, then replace it with `new_bytes` (refuses if SRC changed)."""
    if _read(src) != original_bytes:
        raise Refusal(f"{src} changed since it was read; nothing replaced")
    name = os.path.splitext(os.path.basename(src))[0]
    folder = os.path.join(bundle_dir, "Backup", name)
    os.makedirs(folder, exist_ok=True)
    backup = os.path.join(folder, f"{name}_{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.m8s")
    shutil.copyfile(src, backup)
    if not _same_file(src, backup):
        raise Refusal("backup copy differs from the original; nothing replaced")
    tmp = src + ".tmp"
    with open(tmp, "wb") as f:
        f.write(new_bytes)
    os.replace(tmp, src)
    if _read(src) != new_bytes or M8Project.read_from_file(src).validate() is not None:
        raise Refusal("the replaced file does not read back correctly")
    return backup


# --------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("song")
    ap.add_argument("--bundle", help="the song's folder (holds Samples/ and Backup/); default: the song's own folder when named after it")
    ap.add_argument("--card", help="card root, to copy samples that live outside the bundle")
    ap.add_argument("--order", help="instrument order: old slots, 'x' = the empty slot, e.g. 0,1,3,x,2")
    ap.add_argument("--fix-transpose", action="store_true")
    ap.add_argument("--scheme", choices=["10", "00"], default="10", help="chain/phrase numbering: 10/20/30 (default) or 00/10/20")
    ap.add_argument("--voices", help="song-page voices: for each new voice 1-8 the old voice that moves there, e.g. 1,2,3,7,5,6,4,8")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--out", help="write the result to this new file")
    mode.add_argument("--apply", action="store_true", help="replace SONG in place (after a backup copy)")
    args = ap.parse_args(argv)

    folder = os.path.dirname(os.path.abspath(args.song))
    bundle = args.bundle or (folder if os.path.basename(folder).lower() == os.path.splitext(os.path.basename(args.song))[0].lower() else None)
    order = None
    if args.order:
        order = [t if t == "x" else int(t, 0) for t in args.order.split(",") if t]
    base = 0x10 if args.scheme == "10" else 0x00
    voices = [int(t) for t in args.voices.split(",") if t] if args.voices else None
    try:
        original = _read(args.song)
        old = M8Project.read_from_file(args.song)
        fixes, copies, warnings = resolve_samples(old, bundle, args.card)
        if args.apply and not bundle:
            raise Refusal("--apply needs the song's bundle folder (--bundle) for its Backup/ copy")
        new, notes = rationalise(old, order=order, path_fixes=fixes, fix_transpose=args.fix_transpose, base=base, voices=voices)
        for source, target in copies:
            notes.append(f"copy sample {source} -> {target}")
        data = bytes(new.write())
        checks = verify(old, M8Project.read(data), base=base, voices=voices)
    except (Refusal, NoFreeSlotError) as e:
        print(f"REFUSING: {e}")
        return 1
    for note in notes:
        print("   " + note)
    for warning in warnings:
        print("WARN " + warning)
    for ok, message in checks:
        print(("OK   " if ok else "FAIL ") + message)
    failures = [m for ok, m in checks if not ok]
    if failures:
        print(f"RESULT: FAILED ({len(failures)} errors); nothing written")
        return 1
    if args.out or args.apply:
        try:
            _copy_samples(copies)
            if args.out:
                with open(args.out, "wb") as f:
                    f.write(data)
                print(f"written {args.out}")
            else:
                print(f"replaced {args.song}; previous version saved as {_apply(args.song, original, data, bundle)}")
        except Refusal as e:
            print(f"REFUSING: {e}")
            return 1
    else:
        print("DRY RUN: nothing written (use --out FILE or --apply)")
    print("RESULT: SUCCESS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
