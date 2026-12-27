# m8/conventions/__init__.py
"""House conventions built on top of pym8.

Everything in `m8.api` is convention-free: it models the M8 file format and
makes no assumption about how a song *should* be organised. This package is
where opinions live. Nothing in `m8.api` may import from here (a test
enforces it), so the library stays usable without buying into any of them.

The conventions encoded here:

- **Phrase FE is the blank phrase** (`SILENT`). The numbering schemes never
  move or hand it out, and chain steps holding it keep it.
- **Chains F0-FE are blank chains** (`blanks`): they hold only phrase FE.
  For F1-FD the second digit is the number of steps (F1 = 1, F8 = 8,
  FC = 12); FE is the exception, the 16-step blank, because FF is the empty
  marker. Pick the one that matches the other chains in the song row. The
  schemes never hand these slots to a track.
- **Numbering** (`schemes`): chains and phrases are numbered per track in
  order of first use: 10/20/30 (`column_scheme`), 00/10/20
  (`column_scheme(base=0)`) or 00, 01, 02 (`compact_scheme`).
- **Instruments are slots** (`layout`): used instruments sit contiguous from
  slot 0, then one empty slot, then the parked (unused) instruments. An
  instrument uses the EQ with its own number. (Instrument N playing table N
  is a firmware rule, not a convention: `m8.api` handles it.)
- **Modulators** (`layout`): envelopes in slots 1-2, LFOs in 3-4, every
  switched-off slot at the default.
- **Samplers** (`layout`): transpose off unless the sampler really plays
  more than one pitch; sample paths relative to the song's own `Samples/`.
- **The song page** (`layout`): a completely blank row separates patches;
  a blank cell carries the chain above it on.

Tools: `python -m m8.conventions.analyse SONG.m8s` (read-only report) and
`python -m m8.conventions.rationalise SRC.m8s OUT.m8s` (verified cleanup).
"""

#: The blank phrase: never renumbered, never a destination.
SILENT = 0xFE

#: Chain slots reserved for blank chains: never a destination for other chains.
BLANK_CHAINS = frozenset(range(0xF0, 0xFF))
