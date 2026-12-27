# m8/conventions/blanks.py
"""Blank chains in F0-FE, numbered by length, holding only phrase FE.

F1-FD give the length in the second digit; FE is the 16-step blank, because
FF is the M8's empty marker.
"""
from m8.api.chain import EMPTY_PHRASE, M8Chain, M8ChainStep
from m8.api.song import COL_COUNT, EMPTY_CHAIN
from m8.conventions import BLANK_CHAINS, SILENT


def chain_length(project, chain):
    """Number of filled steps in a chain."""
    return sum(step.phrase != EMPTY_PHRASE for step in project.chains[chain])


def is_blank_chain(project, chain):
    """True if the chain has steps and every one plays an empty phrase."""
    phrases = [step.phrase for step in project.chains[chain] if step.phrase != EMPTY_PHRASE]
    return bool(phrases) and all(project.phrases[p].is_empty() for p in phrases)


def is_reserved_blank(project, chain):
    """True for an F-block slot that is blank (or has no steps): never renumbered."""
    return chain in BLANK_CHAINS and (chain_length(project, chain) == 0 or is_blank_chain(project, chain))


def blank_slot(length):
    """The blank chain number for `length` steps: F1-FD, and FE for 16."""
    if length == 16:
        return 0xFE
    if not 1 <= length <= 13:
        raise ValueError(f"there is no blank chain number for {length} steps")
    return 0xF0 + length


def blank_chain(length):
    chain = M8Chain()
    for step in range(length):
        chain[step] = M8ChainStep(phrase=SILENT, transpose=0)
    return chain


def canonicalise_blanks(project):
    """Point every blank chain on the song page at the F chain for its length.

    Call after orphan chains are cleared. A chain with content sitting in a
    needed F slot is moved below F0 first (the numbering scheme places it
    properly afterwards). F slots holding a blank chain of the wrong length
    are cleared. Returns {old slot: new slot} for the repointed blank chains.
    Raises ValueError if phrase FE is not empty or a length has no number.
    """
    if not project.phrases[SILENT].is_empty():
        raise ValueError("phrase FE must be blank, but it holds content")
    used = []
    for row in project.song:
        for col in range(COL_COUNT):
            if row[col] != EMPTY_CHAIN and row[col] not in used:
                used.append(row[col])
    moves = {c: blank_slot(chain_length(project, c)) for c in used if is_blank_chain(project, c)}

    def repoint(mapping):
        for row in project.song:
            for col in range(COL_COUNT):
                if row[col] in mapping:
                    row[col] = mapping[row[col]]

    for slot in sorted(BLANK_CHAINS):
        if project.chains[slot].is_empty() or is_blank_chain(project, slot):
            continue
        free = next((i for i in range(0xEF, -1, -1) if i not in used and project.chains[i].is_empty()), None)
        if free is None:
            raise ValueError(f"no free chain below F0 to move chain {slot:02X} into")
        project.chains[free] = project.chains[slot].clone()
        project.chains[slot] = M8Chain()
        repoint({slot: free})
        used.append(free)

    repoint(moves)
    for old, new in moves.items():
        if old != new and old not in BLANK_CHAINS:
            project.chains[old] = M8Chain()
    for slot in BLANK_CHAINS:
        if is_blank_chain(project, slot) and blank_slot(chain_length(project, slot)) != slot:
            project.chains[slot] = M8Chain()
    for new in set(moves.values()):
        project.chains[new] = blank_chain(16 if new == 0xFE else new - 0xF0)
    return {old: new for old, new in moves.items() if old != new}


def blank_problems(project):
    """F chains on the song page that are not a blank chain of their own length."""
    used = {row[col] for row in project.song for col in range(COL_COUNT)} & BLANK_CHAINS
    bad = []
    for slot in sorted(used):
        length = chain_length(project, slot)
        if length and (not is_blank_chain(project, slot) or blank_slot(length) != slot):
            bad.append(slot)
    return bad


def uneven_rows(project):
    """[(row, sorted lengths)] for song rows whose chains differ in length."""
    out = []
    for index, row in enumerate(project.song):
        lengths = {chain_length(project, row[col]) for col in range(COL_COUNT) if row[col] != EMPTY_CHAIN}
        if len(lengths) > 1:
            out.append((index, sorted(lengths)))
    return out
