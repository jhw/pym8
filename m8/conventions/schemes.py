# m8/conventions/schemes.py
"""Chain/phrase numbering schemes for a single project.

A scheme decides where each chain and phrase should live; `normalise()`
carries it out with `remapper.renumber()` (which rewrites every reference
across the song) and then blanks the slots that were vacated.

    from m8.conventions.schemes import column_scheme, compact_scheme, normalise

    normalise(project, compact_scheme(project))            # 00, 01, 02, ...
    normalise(project, column_scheme(project))             # 10/20/30
    normalise(project, column_scheme(project, base=0x00))  # 00/10/20

Shared rules:

- The song matrix is walked column by column (track 1 top to bottom, then
  track 2, ...); chains are numbered in order of first use, and phrases in
  order of first use through those chains.
- A chain (or phrase) used by more than one track stays a single slot,
  owned by the first track to use it. Every reference follows it.
- Chains and phrases with content that the song never reaches are kept,
  not deleted: `compact_scheme` numbers them after the used ones,
  `column_scheme` puts them in the highest free slots.
- Instruments, tables and EQs are not renumbered.
- Phrase FE (`SILENT`) is the blank phrase: never moved, never handed out.
- Chain slots F0-FE (`BLANK_CHAINS`) are never handed out. Blank chains
  there stay put; a chain with content there is moved out. These are
  conventions, not part of the file format, which is why this module lives
  in `m8.conventions`.
"""
from m8.api.chain import CHAIN_COUNT, EMPTY_PHRASE, M8Chain
from m8.api.phrase import PHRASE_COUNT, M8Phrase
from m8.api.remapper import NoFreeSlotError, Remapping, renumber
from m8.api.song import COL_COUNT, EMPTY_CHAIN
from m8.conventions import BLANK_CHAINS, SILENT
from m8.conventions.blanks import is_reserved_blank

BLOCK_SIZE = 0x10
OVERFLOW_OFFSET = 0x80

# Slots never handed out. EMPTY_CHAIN and EMPTY_PHRASE are both 0xFF.
_PHRASE_RESERVED = frozenset({EMPTY_PHRASE, SILENT})
_CHAIN_RESERVED = BLANK_CHAINS | {EMPTY_CHAIN}


def song_usage(project):
    """Walk the song column by column.

    Returns (chain_owner, phrase_owner, orphan_chains, orphan_phrases):
    the owner dicts map slot -> owning column, in first-use order; the
    orphan lists hold slots with content the song never reaches.
    """
    chain_owner = {}
    for col in range(COL_COUNT):
        for row in project.song:
            chain = row[col]
            if chain != EMPTY_CHAIN and chain not in chain_owner and not is_reserved_blank(project, chain):
                chain_owner[chain] = col

    phrase_owner = {}
    for chain, col in chain_owner.items():
        for step in project.chains[chain]:
            if step.phrase not in _PHRASE_RESERVED and step.phrase not in phrase_owner:
                phrase_owner[step.phrase] = col

    orphan_chains = [
        i for i, chain in enumerate(project.chains)
        if i not in chain_owner and i != EMPTY_CHAIN and not chain.is_empty()
        and not is_reserved_blank(project, i)
    ]

    # Phrases reached only through orphan chains come first, in that
    # order, then phrases nothing references at all.
    orphan_phrases = []
    for chain in orphan_chains:
        for step in project.chains[chain]:
            phrase = step.phrase
            if phrase not in _PHRASE_RESERVED and phrase not in phrase_owner and phrase not in orphan_phrases:
                orphan_phrases.append(phrase)
    for i, phrase in enumerate(project.phrases):
        if i not in phrase_owner and i not in orphan_phrases and i not in _PHRASE_RESERVED and not phrase.is_empty():
            orphan_phrases.append(i)

    return chain_owner, phrase_owner, orphan_chains, orphan_phrases


def compact_scheme(project) -> Remapping:
    """Number chains and phrases 00, 01, 02, ... with no gaps.

    Song-used slots come first in first-use order, then unused slots that
    still hold content. Phrase FE and chains F0-FE are skipped.
    """
    chain_owner, phrase_owner, orphan_chains, orphan_phrases = song_usage(project)
    chain_targets = [slot for slot in range(0x100) if slot not in _CHAIN_RESERVED]
    phrase_targets = [slot for slot in range(0x100) if slot not in _PHRASE_RESERVED]
    chains = list(chain_owner) + orphan_chains
    phrases = list(phrase_owner) + orphan_phrases
    return Remapping(
        chains=dict(zip(chains, chain_targets)),
        phrases=dict(zip(phrases, phrase_targets)),
    )


def column_slots(col, base=0x10, reserved=_PHRASE_RESERVED):
    """The slots track `col` (0-based) owns under `column_scheme`.

    Its primary block is `base + 0x10 * col`; its overflow block is that
    plus 0x80, wrapping past 0xFF. `reserved` slots are left out: by default
    phrase FE and FF, so the 0xF0 block holds 14 phrases (and no chains).
    """
    start = base + BLOCK_SIZE * col
    slots = []
    for block in (start, start + OVERFLOW_OFFSET):
        for i in range(BLOCK_SIZE):
            slot = (block + i) & 0xFF
            if slot not in reserved:
                slots.append(slot)
    return slots


def _spill_slots(col, base, reserved):
    """Slots outside track `col`'s own two blocks, in the order it borrows them.

    Starts at the block after its own primary block and walks upward,
    wrapping past 0xFF, so track 7 (0x70, own blocks 0x70 and 0xF0) borrows
    0x80-0x8F, then 0x90-0x9F, and so on.
    """
    start = base + BLOCK_SIZE * col
    own = {start & 0xFF, (start + OVERFLOW_OFFSET) & 0xFF}
    slots = []
    for step in range(1, 0x100 // BLOCK_SIZE):
        block = (start + BLOCK_SIZE * step) & 0xFF
        if block in own:
            continue
        for i in range(BLOCK_SIZE):
            slot = block + i
            if slot not in reserved:
                slots.append(slot)
    return slots


def _place(owner, orphans, base, capacity, kind, reserved):
    by_col = {col: [] for col in range(COL_COUNT)}
    for slot, col in owner.items():
        by_col[col].append(slot)

    # Pass 1: every track fills its own blocks, so a neighbour's growth
    # can never take a slot another track owns and uses.
    mapping, extra = {}, {}
    for col, sources in by_col.items():
        own = column_slots(col, base, reserved)
        mapping.update(zip(sources, own))
        if len(sources) > len(own):
            extra[col] = sources[len(own):]

    # Pass 2: a track over its two blocks borrows slots nobody has taken.
    taken = set(mapping.values())
    for col, sources in extra.items():
        free = [slot for slot in _spill_slots(col, base, reserved) if slot not in taken]
        if len(sources) > len(free):
            raise NoFreeSlotError(f"track {col + 1} uses {len(by_col[col])} {kind}s; no room to place them all")
        mapping.update(zip(sources, free))
        taken.update(free[:len(sources)])

    free = [slot for slot in range(capacity - 1, -1, -1) if slot not in taken and slot not in reserved]
    if len(orphans) > len(free):
        raise NoFreeSlotError(f"no room for {len(orphans)} unused {kind}s")
    mapping.update(zip(orphans, free))
    return mapping


def column_scheme(project, base=0x10) -> Remapping:
    """Give each track its own block of chains and phrases.

    With the default `base=0x10` (the "10/20/30" scheme) track 1 uses
    0x10-0x1F, track 2 0x20-0x2F, ... track 8 0x80-0x8F. `base=0x00`
    (the "00/10/20" scheme) shifts that down one block. A track that
    needs more than 16 slots continues in the block 0x80 above its own
    (0x10 -> 0x90, 0x80 -> 0x00). Beyond those two blocks (30 for track 7,
    phrases; the F block has no chains) it borrows slots no other track is
    using, walking up from the block after its own (track 7: 0x80, 0x90,
    ...). Tracks fill their own blocks first, so a borrower never takes a
    slot another track needs. `NoFreeSlotError` only if nothing is left.

    Chains and phrases with content that the song never reaches go in the
    highest free slots.
    """
    if base % BLOCK_SIZE or not 0 <= base < 0x100:
        raise ValueError(f"base must be a multiple of 0x10 below 0x100, got {base:#x}")
    chain_owner, phrase_owner, orphan_chains, orphan_phrases = song_usage(project)
    return Remapping(
        chains=_place(chain_owner, orphan_chains, base, CHAIN_COUNT, "chain", _CHAIN_RESERVED),
        phrases=_place(phrase_owner, orphan_phrases, base, PHRASE_COUNT, "phrase", _PHRASE_RESERVED),
    )


def normalise(project, remap: Remapping) -> None:
    """Move chains and phrases to where `remap` says, in place.

    `renumber()` copies rather than moves; this also blanks every source
    slot that nothing landed in. Schemes from this module map every chain
    and phrase with content, so no data is lost.
    """
    renumber(project, remap)
    for src in set(remap.chains) - set(remap.chains.values()):
        project.chains[src] = M8Chain()
    for src in set(remap.phrases) - set(remap.phrases.values()):
        project.phrases[src] = M8Phrase()
