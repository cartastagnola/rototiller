# Service rules

Rules for a job of the service (`python -m src.LAUNCHtiller services`): read them before adding or
changing one. What each job does is in [Architecture](architecture.md#the-service-being-explored).

1. **In the service, never alone.** A job that must go on after roto is closed runs in the service:
   roto starts no process of its own for it, and stopping the service stops it. The one-off jobs
   started by hand (`full_scan`, `price_scan`, ...) are not services.
2. **A thread or a process.** Light work is a thread of the service. Heavy work (seconds of pure
   Python, a lot of memory) or an event loop of its own is a process that the service starts, with its
   output in `logs/<job>.log`. Heavy computing runs at a low priority (`os.nice(10)`); what measures
   times (the node scout) does not.
   Examples: `SCAN.CHAIN_SCANNER` (thread), `puzzle_cache_round` (process), `SCOUT.ScoutJob` (process).
3. **One owner.** A live job takes an owner lock (`UTILS.OwnerLock`, `db/runtime/<job>.lock`): one process does
   it, the others show who does.
4. **A status line.** The job has a short `status` text, in `statuses()` of `LAUNCHtiller.services`
   (written to `db/runtime/services_status.json` every 5 s), and a row in services, OVERVIEW
   (`SCREENS.SERVICE_JOB_LABELS`). It says what the job does now, or why it does nothing.
5. **A round does not wait.** The rounds of the jobs run one after the other in the loop of the
   service: a round looks, starts or stops, and returns. Slow work goes in the thread or the process.
6. **It stops with the service**, in a few seconds: roto kills a service that takes more than 15 s
   (`ServiceProcess.STOP_WAIT`), for all its jobs together. It never stops a process it did not start.
   A process that runs without an end also stops by itself when the service is gone
   (`SCOUT.scout_follow_service`); so does the worker of a pool (`initializer=UTILS.end_with_parent`): the
   service ends with `os._exit`, which does not stop a pool.
7. **After an error it waits** before it tries again (`RETRY`, 60 s), and the status says the error. An
   error in a job never stops the service.
8. **The user agrees first** to a job that connects to strangers or runs an installed program: it is off
   until they turn it on in its screen, the choice is kept in `db/user/settings.json` (`splash_autostart`,
   `scout_on`), and the same screen turns it off.
9. **Tests and docs.** Tests for the start, the stop and a failure, with a fake process and files in
   `tmp_path` (`tests/test_services.py`, `tests/test_node_scout.py`), never the real settings. In the same
   change: [Architecture](architecture.md), [Data](data.md) (its files, lock and setting),
   [Usage](usage.md) and the [Glossary](glossary.md).
