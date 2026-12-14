# m8/api/playback.py
"""What a song plays, independent of which slots hold it.

Renumbering chains, phrases, instruments, tables or EQs must not change
what a song sounds like. `song_playback()` describes every song cell by
*content*: the chain's steps, each phrase's notes, and each instrument,
table or EQ the phrase reaches, resolved to a comparable key instead of a
slot number. Two projects (or one project before and after a renumbering)
play the same when their `song_playback()` dicts are equal.

By default a slot is identified by its raw bytes. Pass your own
`instrument_key` / `table_key` / `eq_key` when some fields may
legitimately differ, for example a sample path rewritten to a local copy
or an EQ link that now points at the instrument's own slot.

Nothing here knows about house conventions: phrase and chain 0xFE are
ordinary slots.
"""
from m8.api.chain import EMPTY_PHRASE
from m8.api.fx import EMPTY_KEY
from m8.api.phrase import EMPTY_INSTRUMENT
from m8.api.remapper import EQ_REF_FX_KEYS, INSTRUMENT_REF_FX_KEYS, TABLE_REF_FX_KEYS
from m8.api.song import COL_COUNT, EMPTY_CHAIN


def instrument_bytes(project, slot):
    return bytes(project.instruments[slot].write())


def table_bytes(project, slot):
    return bytes(project.tables[slot].write())


def eq_bytes(project, slot):
    return bytes(project.eqs[slot].write())


def phrase_playback(project, phrase, instrument_key=instrument_bytes,
                    table_key=table_bytes, eq_key=eq_bytes):
    """A phrase's 16 steps as (note, velocity, instrument, fx) tuples.

    Instrument, table and EQ slots (in the step and in the values of FX
    commands that reference them) are replaced by their keys. Empty FX
    slots are dropped.
    """
    steps = []
    for step in project.phrases[phrase]:
        instrument = step.instrument
        if instrument != EMPTY_INSTRUMENT and instrument < len(project.instruments):
            instrument = instrument_key(project, instrument)
        fx = []
        for command in step.fx:
            if command.key == EMPTY_KEY:
                continue
            value = command.value
            if command.key in INSTRUMENT_REF_FX_KEYS and value < len(project.instruments):
                value = ("instrument", instrument_key(project, value))
            elif command.key in TABLE_REF_FX_KEYS and value < len(project.tables):
                value = ("table", table_key(project, value))
            elif command.key in EQ_REF_FX_KEYS and value < len(project.eqs):
                value = ("eq", eq_key(project, value))
            fx.append((command.key, value))
        steps.append((step.note, step.velocity, instrument, tuple(fx)))
    return tuple(steps)


def chain_playback(project, chain, **keys):
    """A chain's non-empty steps as (position, transpose, phrase playback)."""
    return tuple(
        (position, step.transpose, phrase_playback(project, step.phrase, **keys))
        for position, step in enumerate(project.chains[chain])
        if step.phrase != EMPTY_PHRASE
    )


def song_playback(project, **keys):
    """{(row, column): chain playback} for every non-blank song cell.

    A blank cell is simply absent, so "blank" and "points at an empty
    chain" stay distinguishable.
    """
    playback = {}
    for row_index, row in enumerate(project.song):
        for col in range(COL_COUNT):
            chain = row[col]
            if chain != EMPTY_CHAIN:
                playback[(row_index, col)] = chain_playback(project, chain, **keys)
    return playback
