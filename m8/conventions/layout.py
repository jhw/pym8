# m8/conventions/layout.py
"""House layout rules for a song, as checks and small fixers.

Everything here encodes a convention (see `m8.conventions`); the checks
only report, and the fixers only return new objects, so callers decide what
gets written.
"""
import os
from dataclasses import dataclass

from m8.api.chain import EMPTY_PHRASE
from m8.api.instruments.sampler import M8Sampler
from m8.api.modulator import M8AHDModulator, M8LFOModulator
from m8.api.remapper import walk_song
from m8.api.song import COL_COUNT, EMPTY_CHAIN
from m8.conventions import SILENT
from m8.conventions.blanks import is_reserved_blank
from m8.conventions.schemes import song_usage

SAMPLES_DIR = "Samples"          # a bundle's own sample folder, and the prefix of relative paths
MOD_COUNT = 4                    # modulator slots per instrument: 1-2 envelopes, 3-4 LFOs

#: What the M8 writes into a switched-off envelope / LFO slot.
_OFF_ENVELOPE = bytes.fromhex("00ff000080ff")
_OFF_LFO = bytes.fromhex("30ff000010ff")


# ---------------------------------------------------------------- song page

def patches(project):
    """Row spans (first, last) of the song page's patches.

    A patch is a block of consecutive non-blank rows; only a completely
    blank row separates two patches.
    """
    busy = [any(row[col] != EMPTY_CHAIN for col in range(COL_COUNT)) for row in project.song]
    spans, row = [], 0
    while row < len(busy):
        if not busy[row]:
            row += 1
            continue
        first = row
        while row < len(busy) and busy[row]:
            row += 1
        spans.append((first, row - 1))
    return spans


def reachable(project):
    """(chains, phrases) the song reaches, excluding blank F chains and phrase FE."""
    chains = {c for row in project.song for c in (row[col] for col in range(COL_COUNT))
              if c != EMPTY_CHAIN and not is_reserved_blank(project, c)}
    phrases = {step.phrase for chain in chains for step in project.chains[chain]} - {EMPTY_PHRASE, SILENT}
    return chains, phrases


def duplicates(project):
    """Groups of reachable phrases / chains that are identical and owned by the same track.

    Returns (phrase_groups, chain_groups), each a list of slot lists (lowest
    slot first). Content shared *between* tracks is accepted practice and
    is not reported.
    """
    chain_owner, phrase_owner, _, _ = song_usage(project)

    def groups(owner, items, size):
        found = {}
        for slot, col in owner.items():
            found.setdefault((col, bytes(items[slot].write())), []).append(slot)
        return [sorted(v) for v in found.values() if len(v) > 1]

    return groups(phrase_owner, project.phrases, 16), groups(chain_owner, project.chains, 16)


# -------------------------------------------------------------- instruments

def concrete_instruments(project):
    return [i for i in range(len(project.instruments)) if project.instruments.is_concrete(i)]


@dataclass
class InstrumentLayout:
    active: list           # slots the song reaches (phrase steps and INS/NXT commands)
    parked: list           # concrete slots it does not
    conformant: bool       # active contiguous from 0, one empty slot, parked contiguous after it


def instrument_layout(project):
    reach = set(walk_song(project).instruments)
    concrete = concrete_instruments(project)
    active = [i for i in concrete if i in reach]
    parked = [i for i in concrete if i not in reach]
    ok = active == list(range(len(active))) and (
        not parked or parked == list(range(len(active) + 1, len(active) + 1 + len(parked))))
    return InstrumentLayout(active, parked, ok)


# --------------------------------------------------------------- modulators

def _is_lfo(modulator):
    return isinstance(modulator, M8LFOModulator)


def default_modulators(project):
    """Four switched-off modulators at the project's own default values.

    Per slot, the most common switched-off value among the project's
    instruments; the M8's usual defaults when there is none.
    """
    counts = [{} for _ in range(MOD_COUNT)]
    for slot in concrete_instruments(project):
        for k, modulator in enumerate(getattr(project.instruments[slot], "modulators", [])):
            if modulator.destination == 0:
                raw = bytes(modulator.write())
                counts[k][raw] = counts[k].get(raw, 0) + 1
    out = []
    for k in range(MOD_COUNT):
        fallback = _OFF_LFO if k >= 2 else _OFF_ENVELOPE
        raw = max(counts[k], key=counts[k].get) if counts[k] else fallback
        out.append((M8LFOModulator if k >= 2 else M8AHDModulator).read(raw))
    return out


def compact_modulators(instrument, defaults):
    """The four modulators in layout order: envelopes 1-2, LFOs 3-4, off slots default.

    Trig and tracking modulators count as envelopes. A third envelope or
    LFO overflows into the other pair's free slots. Relative order is kept.
    """
    on = [m for m in instrument.modulators if m.destination != 0]
    envelopes = [m for m in on if not _is_lfo(m)]
    lfos = [m for m in on if _is_lfo(m)]
    slots = [None] * MOD_COUNT
    for k, m in enumerate(envelopes[:2]):
        slots[k] = m
    for k, m in enumerate(lfos[:2]):
        slots[2 + k] = m
    for m in envelopes[2:]:
        slots[next(k for k in (2, 3) if slots[k] is None)] = m
    for m in lfos[2:]:
        slots[next(k for k in (0, 1) if slots[k] is None)] = m
    return [slots[k] if slots[k] is not None else defaults[k].clone() for k in range(MOD_COUNT)]


def _placement(envelopes, lfos):
    """Slot kinds ('E' / 'L' / None) for that many switched-on envelopes and LFOs."""
    slots = [None] * MOD_COUNT
    for k in range(min(envelopes, 2)):
        slots[k] = "E"
    for k in range(min(lfos, 2)):
        slots[2 + k] = "L"
    for _ in range(envelopes - 2):
        slots[next(k for k in (2, 3) if slots[k] is None)] = "E"
    for _ in range(lfos - 2):
        slots[next(k for k in (0, 1) if slots[k] is None)] = "L"
    return slots


def modulator_problems(instrument, defaults):
    """Slots (1-based) breaking the modulator layout.

    A switched-on modulator is misplaced when its kind does not match
    where the layout puts that many envelopes and LFOs; a switched-off one
    when it differs from the default for its slot. The order of modulators
    within a kind is not judged, so `compact_modulators` output always passes.
    """
    modulators = list(instrument.modulators)
    on = [m for m in modulators if m.destination != 0]
    expected = _placement(sum(1 for m in on if not _is_lfo(m)), sum(1 for m in on if _is_lfo(m)))
    problems = []
    for k, modulator in enumerate(modulators):
        if modulator.destination == 0:
            ok = expected[k] is None and bytes(modulator.write()) == bytes(defaults[k].write())
        else:
            ok = expected[k] == ("L" if _is_lfo(modulator) else "E")
        if not ok:
            problems.append(k + 1)
    return problems


# ----------------------------------------------------------------- samplers

def samplers(project):
    return [i for i in concrete_instruments(project) if isinstance(project.instruments[i], M8Sampler)]


def _signed(value):
    return value - 256 if value >= 128 else value


def sampler_pitches(project):
    """{sampler slot: sounding pitches}: written note plus chain-step transpose."""
    chains, _ = reachable(project)
    pitches = {}
    for chain in chains:
        for step in project.chains[chain]:
            if step.phrase in (EMPTY_PHRASE, SILENT):
                continue
            for note_step in project.phrases[step.phrase]:
                if note_step.note < 0x80 and note_step.instrument < len(project.instruments):
                    pitches.setdefault(note_step.instrument, set()).add(
                        note_step.note + _signed(step.transpose))
    return pitches


def sampler_problems(project):
    """(slot, message) for samplers that break the sampler rules."""
    pitches = sampler_pitches(project)
    out = []
    for slot in samplers(project):
        ins = project.instruments[slot]
        if ins.transpose and len(pitches.get(slot, ())) <= 1:
            out.append((slot, "transpose ON but it plays at most one pitch"))
        path = (ins.sample_path or "").strip()
        if path and not path.startswith(SAMPLES_DIR + "/"):
            out.append((slot, f"sample path is not relative to the song's Samples/: {path}"))
    return out


def unreferenced_samples(project, bundle_dir):
    """Files in <bundle>/Samples that no sampler (parked ones included) points at."""
    folder = os.path.join(bundle_dir, SAMPLES_DIR)
    if not os.path.isdir(folder):
        return []
    used = {os.path.basename((project.instruments[i].sample_path or "").strip()).lower()
            for i in samplers(project)}
    return sorted(f for f in os.listdir(folder)
                  if not f.startswith("._") and f.lower() not in used)


# ----------------------------------------------------------------- ownership

def eq_ownership_problems(project):
    """Instruments whose EQ is not the EQ with their own slot number."""
    return [i for i in concrete_instruments(project)
            if project.instruments[i].associated_eq != i]
