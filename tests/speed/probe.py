"""Runs inside the roto under test (started by tests/speed/runner.py, in its own folder): opens one
screen, presses its keys, and measures every frame until the screen has all its data.

A frame is timed from its start (KEYBOARD.processing) to the sleep that ends it. The text of the
screen is read between two frames, outside the timed part."""
import curses
import json
import os
import re
import signal
import sys
import threading
import time

QUIET_FOR = 2.0  # s without a change, a loading thread or work in the background: all is loaded
QUIET_CPU = 0.15  # of one core: less work than this in the background is rest
REST_FRAMES = 60  # frames measured once all is loaded
UNFINISHED = re.compile(r'\b(loading|reading|building|computing|counting)\b[^|]*\.\.\.', re.I)


def filled_at(screens: list, part: float):
    """When this part of the rows with text at the end had a text, whatever it said, and nothing said
    it was loading: s, None without rows. screens: (s, rows of text), one for each change"""
    def filled(row):
        return any(c.isalnum() for c in row)
    rows = [i for i, row in enumerate(screens[-1][1]) if filled(row)] if screens else []
    for t, text in screens if rows else ():
        if sum(i < len(text) and filled(text[i]) for i in rows) >= part * len(rows) \
                and not any(UNFINISHED.search(row) for row in text):
            return t
    return None


class Phase:
    """What is measured from an action (the screen opened, some keys pressed) to the rest after it"""
    def __init__(self, name, live=False):
        self.name, self.start = name, time.perf_counter()
        self.live = live  # new rows go on coming: the data is there when the rows are filled
        self.frames = []  # (s since the start, s of wall time, s of CPU of the drawing thread)
        self.screens = []  # (s since the start, rows of text): one for each change
        self.threads = {}  # name -> [first seen, last seen], s since the start
        self.background = 0.0  # s of CPU of the other threads
        self.rest = []  # the frames once all is loaded, as in frames
        self.rest_cpu = None  # (process CPU, wall time) when the rest starts
        self.unfinished = self.scope = ''

    def result(self, timed_out):
        final = self.screens[-1][1] if self.screens else []
        rows = [i for i, row in enumerate(final) if row.strip()]

        def shown(text):
            return sum(i < len(text) and text[i] == final[i] for i in rows) / max(len(rows), 1)
        most, every = next((t for t, text in self.screens if shown(text) >= 0.8), None), None
        if self.live:
            most, every = filled_at(self.screens, 0.8), filled_at(self.screens, 1.0)
        rest_cpu, rest_wall = self.rest_cpu
        return {
            'phase': self.name,
            'first_ms': self.frames[0][1] * 1000 if self.frames else None,  # the frame that opens it
            'most_s': most, 'all_s': every if every is not None else self.screens[-1][0] if self.screens else 0.0,
            'longest_frame_ms': max((f[1] for f in self.frames + self.rest), default=0) * 1000,
            'longest_frame_at_s': max(self.frames, key=lambda f: f[1])[0] if self.frames else 0,
            'background_cpu_s': self.background,
            'frame_ms': sorted(f[2] for f in self.rest)[len(self.rest) // 2] * 1000 if self.rest else None,
            'drawing_percent': 100 * sum(f[2] for f in self.rest) / rest_wall if rest_wall else None,
            'others_percent': max(0.0, 100 * (rest_cpu - sum(f[2] for f in self.rest)) / rest_wall) if rest_wall else None,
            'scope': self.scope,  # what the keys selected, its row and its tab
            'timed_out': timed_out, 'unfinished': self.unfinished,
            'threads': {k: [round(a, 2), round(b, 2)] for k, (a, b) in self.threads.items() if b - a > 0.1},
            'changes': [round(t, 2) for t, _ in self.screens], 'screen': final,
        }


class Probe:
    def __init__(self, scenarios, out, ui, screens, timeout):
        self.scenario, self.waiting = scenarios[0], list(scenarios[1:])  # one, or several in this roto (--batch)
        self.out, self.ui, self.screens, self.timeout = out, ui, screens, timeout
        self.done = []  # the results of the scenarios before this one
        self.menu = None  # the scope of the main menu, to go back to between two scenarios
        self.leaving = None  # the state of roto, when the frame being drawn is the last of a scenario
        self.born = time.perf_counter()
        self.phase = None
        self.steps = None
        self.results = []
        self.frame_start = self.frame_cpu = self.frame_end = None
        self.own_cpu = 0.0  # of this probe, taken away from the process
        self.last = (time.perf_counter(), time.process_time(), time.thread_time(), 0.0)
        self.loads = []  # (time, background CPU s, wall s) of the last seconds
        self.known_threads = set()
        self.skip = False
        self.keys = []  # of the step, not pressed yet
        self.last_change = time.perf_counter()
        self.first_menu = None
        self.sampler = None
        if self.scenario.get('profile'):
            self.sampler = Sampler(self)
            self.sampler.start()

    # -- called by roto --
    def frame_done(self):
        if self.frame_end is None:
            self.frame_end = (time.perf_counter(), time.thread_time())
            if self.leaving is not None:  # between two frames: a frame starts and ends on one screen
                self.leaving.activeScope, self.leaving = self.menu, None

    def tick(self, stdscr, state, active):
        """Before each frame: the last one is over"""
        self.frame_done()
        cpu = time.thread_time()
        try:
            self.measure(stdscr, state, active)
        except Exception:
            import traceback
            self.finish(error=traceback.format_exc())
        self.own_cpu += time.thread_time() - cpu
        self.frame_end = None
        self.frame_start, self.frame_cpu = time.perf_counter(), time.thread_time()

    # -- the measures --
    def background_rate(self, now):
        """The CPU of the other threads over the last second, as a part of one core"""
        process, main = time.process_time(), time.thread_time()
        t0, p0, m0, _ = self.last
        self.last = (now, process, main, 0.0)
        used = max(0.0, (process - p0) - (main - m0))
        self.loads = [x for x in self.loads if now - x[0] < 1.0] + [(now, used, now - t0)]
        return used, sum(x[1] for x in self.loads) / max(sum(x[2] for x in self.loads), 1e-6)

    def text(self, stdscr):
        """The rows of the screen without the header, the loading line and the footer, digits as 0:
        a clock that goes on is not a change"""
        height, width = stdscr.getmaxyx()
        rows = [stdscr.instr(y, 0, width).decode('utf8', 'replace').rstrip('\0 ') for y in range(1, height - 1)]
        return rows

    def measure(self, stdscr, state, active):
        now = time.perf_counter()
        used, rate = self.background_rate(now)
        rows = self.text(stdscr)
        shape = [re.sub(r'\d', '0', row) for row in rows[1:]]
        if shape != getattr(self, 'shape', None):
            self.shape, self.last_change = shape, now
            changed = True
        else:
            changed = False
        loading = [t.name for t in state.running_threads if t.is_alive()]

        phase = self.phase
        if phase is None:
            self.before_opening(state, now, rate, loading)
            return
        if self.keys:
            self.press(state)
            self.last_change = now
        since = self.frame_start - phase.start
        frame = (since, self.frame_end[0] - self.frame_start, self.frame_end[1] - self.frame_cpu)
        if self.skip:
            self.skip = False
            phase.start = self.frame_end[0]
            return
        if phase.rest_cpu is not None:
            phase.rest.append(frame)
            if len(phase.rest) >= REST_FRAMES:
                cpu0, wall0, own0 = phase.rest_cpu
                scope = state.activeScope
                phase.scope = f"{scope.name[-40:]} row {scope.cursor} tab {scope.main_scope.data.get('tab', scope.main_scope.data.get('block_tab'))}"
                phase.rest_cpu = (time.process_time() - cpu0 - (self.own_cpu - own0), now - wall0)
                self.next_step(phase, state, timed_out=phase.late)
            return
        phase.frames.append(frame)
        phase.background += used
        if changed or not phase.screens:
            phase.screens.append((now - phase.start, shape))
        for thread in threading.enumerate():
            if thread.ident not in self.known_threads:
                seen = phase.threads.setdefault(thread.name, [now - phase.start, 0])
                seen[1] = now - phase.start
        unfinished = next((m.group(0) for m in map(UNFINISHED.search, shape) if m), '')
        quiet = now - self.last_change > QUIET_FOR and not loading and rate < QUIET_CPU
        waited = now - phase.start
        # a `...` that stays with nothing at work is no loading: a value that will not come
        if waited > QUIET_FOR and quiet or waited > self.timeout:
            phase.late, phase.unfinished = waited > self.timeout, unfinished
            phase.rest_cpu = (time.process_time(), now, self.own_cpu)

    def before_opening(self, state, now, rate, loading):
        scope = state.activeScope
        if scope.name == 'intro':
            if 'main_menu' in scope.sub_scopes and hasattr(state, 'cache_updater'):
                state.activeScope = scope.sub_scopes['main_menu']
            return
        if self.first_menu is None:
            self.first_menu = now
            self.menu = self.menu or scope
        if now - self.first_menu < (0 if self.done else QUIET_FOR) or ((loading or rate > QUIET_CPU) and now - self.born < 90):
            self.quiet_since = now
            return
        if now - self.quiet_since < 1.0 and now - self.born < 90:
            return
        self.start = {'menu_s': self.first_menu - self.born, 'quiet_s': self.quiet_since - self.born}
        self.steps = list(self.scenario.get('steps', []))
        self.known_threads = {t.ident for t in threading.enumerate()}
        self.last_change = now
        self.screens_open(state)
        self.phase = Phase('open', self.scenario.get('live', False))
        self.skip = True  # the frame of the menu, already begun

    def screens_open(self, state):
        import tests.speed.scenarios as SCENARIOS
        SCENARIOS.OPEN[self.scenario['open']](self.screens, state, **self.scenario.get('args', {}))

    def next_step(self, phase, state, timed_out):
        self.results.append(phase.result(timed_out))
        if not self.steps:
            if self.waiting:
                self.next_scenario(state)
                return
            self.finish()
        name, keys = self.steps.pop(0)
        self.known_threads = {t.ident for t in threading.enumerate()}
        self.last_change = time.perf_counter()
        self.phase = Phase(name, self.scenario.get('live', False))
        self.keys = list(keys)
        self.press(state)

    def press(self, state):
        """The next key of the step: one a frame, two in one frame are one move. A text is an action:
        'table' goes into the table of the screen, 'name=value' sets the data of the screen"""
        key = self.keys.pop(0)
        main_scope = state.activeScope.main_scope
        if key == 'table':
            tables = [scope for scope in main_scope.sub_scopes.values() if 'table_columns' in scope.data]
            if tables:
                main_scope.select_sub_scope(tables[-1])
                state.activeScope = tables[-1]
        elif isinstance(key, str):
            name, value = key.split('=')
            main_scope.data[name] = value
        else:
            curses.ungetch(key)

    def next_scenario(self, state):
        """--batch: back to the main menu, and once it is at rest the next screen opens"""
        self.save()
        self.scenario, self.results, self.phase = self.waiting.pop(0), [], None
        self.born = self.quiet_since = time.perf_counter()
        self.first_menu, self.loads = None, []
        self.leaving = state

    def save(self, error=None):
        self.done.append({'name': self.scenario['name'], 'start': getattr(self, 'start', None),
                          'phases': self.results, 'error': error,
                          'profile': self.sampler.result() if self.sampler else None})
        with open(self.out + '.new', 'w') as f:
            json.dump(self.done, f)
        os.replace(self.out + '.new', self.out)  # never half written: the runner can stop this roto

    def finish(self, error=None):
        self.save(error)
        os._exit(0)  # this copy of roto has nothing to save


class Sampler(threading.Thread):
    """--profile: where the time goes. Every 5 ms it looks at the line each thread is on, and counts it for
    the phase, loading or at rest: the functions of src/ on its stack, and the line of src/ it is at.
    The drawing thread counts only inside a frame, and it samples itself, with a signal: another
    thread sees it only when it gives the GIL up, nearly always in stdscr.refresh(), which then
    looks like all of the frame. The other threads have this error too: a call that gives the GIL
    up (sqlite, a read) counts for more than its time"""
    def __init__(self, probe):
        super().__init__(daemon=True, name='sampler')
        self.probe, self.counts, self.waiting = probe, {}, set()
        signal.signal(signal.SIGPROF, self.sample_drawing)
        signal.setitimer(signal.ITIMER_PROF, 0.002, 0.002)  # every 2 ms of CPU

    def part(self, phase) -> str:
        return f"{phase.name} {'loading' if phase.rest_cpu is None else 'at rest'}"

    def sample_drawing(self, _, frame):
        if self.probe.phase is not None and self.probe.frame_end is None:
            self.count((self.part(self.probe.phase), 'DRAWING'), frame)

    def run(self):
        main = threading.main_thread().ident
        while True:
            time.sleep(0.005)
            phase = self.probe.phase
            if phase is None:
                continue
            if not self.waiting:  # the threads there before the screen opened
                self.waiting = {re.sub(r'-\d+', '', t.name) for t in threading.enumerate()
                                if t.ident in self.probe.known_threads}
            names = {t.ident: re.sub(r'-\d+', '', t.name) for t in threading.enumerate()}
            part = self.part(phase)
            for ident, frame in sys._current_frames().items():
                if ident in (self.ident, main):
                    continue
                self.count((part, names.get(ident, '?')), frame)

    def count(self, key, frame):
        stack = []
        while frame is not None:
            if '/src/' in frame.f_code.co_filename:
                stack.append((os.path.basename(frame.f_code.co_filename), frame.f_code.co_name, frame.f_lineno))
            frame = frame.f_back
        if not stack:
            return
        counts = self.counts.setdefault(key, [0, {}, {}])
        counts[0] += 1
        for name in {f'{f}:{fn}' for f, fn, _ in stack}:
            counts[1][name] = counts[1].get(name, 0) + 1
        line = '{0}:{2} {1}'.format(*stack[0])
        counts[2][line] = counts[2].get(line, 0) + 1

    def result(self):
        out = []
        for (part, thread), (n, functions, lines) in list(self.counts.items()):
            if thread in self.waiting and max(lines.values()) > 0.9 * n:
                continue  # a job of roto that waits for its next round
            out.append({'part': part, 'thread': thread, 'seconds': n * (0.002 if thread == 'DRAWING' else 0.005),
                        'functions': sorted(((round(100 * c / n), k) for k, c in functions.items()), reverse=True)[:22],
                        'lines': sorted(((round(100 * c / n), k) for k, c in lines.items()), reverse=True)[:8]})
        return sorted(out, key=lambda x: -x['seconds'])


class Clock:
    """The time module of UItiller: the sleep that ends a frame tells the probe"""
    def __init__(self, probe):
        self.probe = probe

    def __getattr__(self, name):
        return getattr(time, name)

    def sleep(self, seconds):
        if threading.current_thread() is threading.main_thread():  # not of a thread of the module
            self.probe.frame_done()
        time.sleep(seconds)


def main(scenario_path, out, timeout):
    import src.CONFtiller as CONF
    CONF.SHOW_LEVEL = 'dev'
    import src.UItiller as UI
    import src.SCREENStiller as SCREENS
    import src.UTILStiller as UTILS
    UTILS.limit_malloc_arenas()
    with open(scenario_path) as f:
        scenarios = json.load(f)
    UI.CATNAME.UPDATER.start = lambda *a, **k: None  # no download
    probe = Probe(scenarios, out, UI, SCREENS, float(timeout))
    processing = UI.KEYBOARD.processing

    def timed_processing(stdscr, state, keyboard, active):
        probe.tick(stdscr, state, active)
        keyboard_result = processing(stdscr, state, keyboard, state.activeScope)
        return keyboard_result
    UI.KEYBOARD.processing = timed_processing
    UI.time = Clock(probe)
    UI.curses_main_loop()
    probe.finish(error=UI.CRASH or 'the main loop ended before the measure')


if __name__ == '__main__':
    main(*sys.argv[1:])
