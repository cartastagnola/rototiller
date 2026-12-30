# rototiller

A terminal UI for a Chia full node (see `README.md`). Rules for anyone working on the code.

- **Screens:** before creating or changing a screen (a view in `src/SCREENStiller.py` or an
  element in `src/ELEMENTStiller.py`), read [docs/ui-rules.md](docs/ui-rules.md) and check the
  screen against it before saying it is done.
- **Services:** before adding or changing a job of the service (what runs in the background, also
  after roto is closed), read [docs/service-rules.md](docs/service-rules.md) and check the job against it.
- **Words:** the words for puzzles are in [docs/glossary.md](docs/glossary.md). Use them in
  code, screens and docs; when a new word is named or one changes meaning, update the glossary
  in the same change.
- **Modules:** new code goes in the existing `src/<AREA>tiller.py` module of its subject (puzzle
  logic in `PUZZLEtiller.py`, scanning in `SCANtiller.py`). When an import cycle prevents it,
  split the code between the two existing modules. A new module is a decision, not a default.
- **Catalog duplicates:** when you add puzzles from a source (an entry of
  `resources/puzzles/puzzle_sources.json`) and a puzzle has the same puzzle hash as one
  already in the catalog, ask the user what to do before building. The usual answer is to keep
  the older one: `exclude` the file from the new source.
- **Overrides:** an AI that writes or changes an entry of a file of
  `resources/puzzles/catalog/overrides/` (`puzzle_overrides.json`, `layered_puzzle_overrides.json`,
  `solution_action_overrides.json`, `spend_bundle_overrides.json`, `tail_overrides.json`) sets `by` to its model id and removes `checked`:
  only a person sets `checked` (see [resources/puzzles/README.md](resources/puzzles/README.md)).
- **Docs:** `docs/` describes how the code behaves now. A change that alters what a doc
  describes updates that doc in the same change.
