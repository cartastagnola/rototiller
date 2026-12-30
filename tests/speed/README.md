# The speed of the screens

Each screen is opened in a real roto, with something heavy to show, and measured: how long its data takes, and how
much CPU it uses. The aim: data as fast as possible, the CPU as low as possible, and to know what loads later.

```
python -m tests.speed.runner                      # every screen, a table (about 20 minutes)
python -m tests.speed.runner address cats         # the ones whose name starts so
python -m tests.speed.runner --json speed.json    # every measure, also the final text of each screen
python -m tests.speed.runner --profile cats       # and where the time goes: functions and lines, for each thread
pytest --speed tests/test_screen_speed.py         # the same, against the limits
```

Without `--speed`, pytest skips the measures and only checks that every `ready` screen has a scenario.

## How it runs

- The node must be running. The rotos under test run one after the other in `~/.cache/rototiller_screen_speed`, on
  one copy of `db/`, removed at the end: the real databases are only read. The folder is outside the repo, so a
  sync program does not send the copy to other computers. On btrfs and xfs the copy shares the blocks of the
  originals; on another disk it needs as much free space as `db/`.
- The runner holds the locks of the service: the roto under test does what one does while the service runs.
- `probe.py` runs inside that roto. It opens the screen, waits until it is at rest (2 s with no change, no loading
  thread and no work in the background), measures 60 frames, then does the next step.
- The files are usually in the memory of the system already: just after the computer starts, all is slower.

## The columns

| Column | What it is |
| --- | --- |
| `open` | the frame that opens the screen, or that takes the key |
| `most` | until 80% of the rows show what they show at the end |
| `all` | until the last change: the secondary data too |
| `longest` | the longest frame: roto does not answer the keys meanwhile |
| `frame` | the CPU of the drawing of one frame, at rest (a frame has 33 ms) |
| `draw`, `other` | the CPU at rest, of one core: the drawing, the other threads |
| `work` | the CPU the other threads used until the rest |
| the end | the threads that ran meanwhile, with the second they were last seen |

## Scenarios and limits

They are in `scenarios.py`. A new screen needs a scenario with the heaviest thing it can show; the addresses are fixed,
the biggest bundle, puzzle and TAIL are looked for in the databases. `LIMIT` is what every screen may take;
`LIMITS` has the scenarios with limits of their own: write the reason next to each.
