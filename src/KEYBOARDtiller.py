from __future__ import annotations
import curses
import src.CONFtiller as CONF
import src.TYPEStiller as TYPE


# move this part in a funciton to process input, and then run this inside the
# scope execution. Easier to change a scope behaviuor if needed.
# EG: func_input_proces_visual, func_input_process_insert
# and call it when the scope is active
# key sequences that curses does not turn into a key with the TERM roto uses: inside tmux it is
# xterm-256color (see rototiller), whose Home is ESC O H, but tmux sends ESC [ 1 ~
# ctrl-← and ctrl-→ have no curses constant: two codes of our own, outside unicode's characters
# in use (plane 15, private use). curses gives its own code when the terminfo has kLFT5/kRIT5
KEY_CTRL_LEFT = 0xF0001
KEY_CTRL_RIGHT = 0xF0002
ESCAPE_SEQUENCES = {
    '[1~': curses.KEY_HOME, '[7~': curses.KEY_HOME, '[H': curses.KEY_HOME, 'OH': curses.KEY_HOME,
    '[1;5D': KEY_CTRL_LEFT, '[1;5C': KEY_CTRL_RIGHT,
}
CTRL_H = 8   # the terminals here send ^? (127) for backspace, so ^H is only ctrl-h
CTRL_L = 12  # ctrl-j is not used: it is the same byte as enter (10)
CTRL_F = 6
CTRL_Q = 17  # quit, also in a text field: the terminal flow control (IXON) is off, see UI.interFace
CTRL_R = 18  # with a dev flag: reload roto on the same screen (UI.save_reload_path), also in a text field


def ctrl_arrow(key: int):
    """KEY_CTRL_LEFT / KEY_CTRL_RIGHT for a ctrl-arrow decoded by curses itself, else the key"""
    if key < 0 or key == KEY_CTRL_LEFT or key == KEY_CTRL_RIGHT:
        return key
    try:
        name = curses.keyname(key)
    except ValueError:
        return key
    return {b'kLFT5': KEY_CTRL_LEFT, b'kRIT5': KEY_CTRL_RIGHT}.get(name, key)


def escape_sequence(stdscr):
    """After an esc (27) from getch: the key of the sequence that follows it in the input, 27 for
    a plain esc (nothing follows, or not a sequence: that key is put back), None for a sequence
    not in ESCAPE_SEQUENCES (read and dropped, so it does not work as esc and as letters)"""
    first = stdscr.getch()
    if first == -1:
        return 27
    if first not in (ord('['), ord('O')):
        curses.ungetch(first)
        return 27
    seq = chr(first)
    while len(seq) < 8:
        k = stdscr.getch()
        if k == -1:
            break
        seq += chr(k)
        if 0x40 <= k <= 0x7e and len(seq) > 1:  # the final byte of the sequence
            break
    return ESCAPE_SEQUENCES.get(seq)


def processing(stdscr, screen_state: TYPE.ScreenState, keyboard_state: TYPE.KeyboardState,
               active_scope: TYPE.Scope):

    exit_roto = False

    while True:
        key = stdscr.getch()
        if key == -1:
            break
        if key == 27:
            key = escape_sequence(stdscr)
            if key is None:  # a sequence curses does not know: no key
                continue
        key = ctrl_arrow(key)

        if key >= 0:
            keyboard_state.key = chr(key)
            keyboard_state.keys.append(chr(key))

        if key == curses.KEY_ENTER or key == 10 or key == 13:
            keyboard_state.enter = True
            return
        if key == 27:
            keyboard_state.esc = True
            return
        if key == CTRL_Q:
            keyboard_state.quit = True
            continue
        if key == CTRL_R:
            keyboard_state.reload = True
            continue
        match active_scope.mode:
            case TYPE.ScopeMode.INSERT:
                match key:
                    case curses.KEY_BACKSPACE:
                        idx = active_scope.data['cursor'] - 1
                        if idx < 0:
                            pass
                        else:
                            s = active_scope.data['prompt']
                            active_scope.data['prompt'] = s[:idx] + s[idx + 1:]
                            active_scope.data['cursor'] -= 1
                    case curses.KEY_DC:
                        idx = active_scope.data['cursor']
                        s = active_scope.data['prompt']
                        if idx > len(s):
                            pass
                        else:
                            active_scope.data['prompt'] = s[:idx] + s[idx + 1:]
                    case curses.KEY_LEFT:
                        active_scope.data['cursor'] -= 1
                    case curses.KEY_RIGHT:
                        active_scope.data['cursor'] += 1
                    case curses.KEY_UP:
                        if active_scope.data.get('prompt_dropdown'):
                            keyboard_state.moveUp = True
                    case curses.KEY_DOWN:
                        if active_scope.data.get('prompt_dropdown'):
                            keyboard_state.moveDown = True
                    case 22:  # ctrl-v
                        keyboard_state.paste = True
                    case k if k in (KEY_CTRL_LEFT, KEY_CTRL_RIGHT, CTRL_F):
                        pass  # not a character for the prompt
                    case k if k >= curses.KEY_MIN:
                        pass  # a curses key, not a character: KEY_RESIZE (410) wrote 'ƚ' in the prompt
                    case _:
                        idx = active_scope.data['cursor']
                        s = active_scope.data['prompt']
                        active_scope.data['prompt'] = s[:idx] + chr(key) + s[idx:]
                        active_scope.data['cursor'] += 1

            case TYPE.ScopeMode.VISUAL:

                if key == ord('q'):
                    keyboard_state.quit = True  # the quit banner asks first (UI.quit_banner)

                if key == KEY_CTRL_LEFT or key == CTRL_H:
                    keyboard_state.jumpLeft = True
                elif key == KEY_CTRL_RIGHT or key == CTRL_L:
                    keyboard_state.jumpRight = True
                elif key == ord('j') or key == curses.KEY_DOWN:
                    keyboard_state.moveDown = True
                elif key == ord('k') or key == curses.KEY_UP:
                    keyboard_state.moveUp = True
                elif key == ord('h') or key == curses.KEY_LEFT:
                    keyboard_state.moveLeft = True
                elif key == ord('l') or key == curses.KEY_RIGHT:
                    keyboard_state.moveRight = True
                elif key == curses.KEY_MOUSE:
                    keyboard_state.mouse = True
                elif key == ord('y'):
                    # ctrl-c is not a copy key: curses runs in cbreak mode, so the terminal turns
                    # ctrl-c into SIGINT and getch never sees it (it closes the app).
                    # To use it as copy, catch SIGINT (signal.signal) and set yank there, or switch
                    # to curses.raw() and match key 3; then the app has to be closed with q or ctrl-q.
                    keyboard_state.yank = True
                elif key == ord('0') or key == curses.KEY_HOME:
                    keyboard_state.home = True
                elif key == curses.KEY_PPAGE:
                    keyboard_state.pageUp = True
                elif key == curses.KEY_NPAGE:
                    keyboard_state.pageDown = True
                elif key == 22 or key == ord('p'):  # ctrl-v
                    keyboard_state.paste = True
                elif key == curses.KEY_DC or key == curses.KEY_BACKSPACE or key == ord('d'):  # delete
                    keyboard_state.delete = True
                elif key == ord('/') or key == CTRL_F:
                    keyboard_state.search = True
                elif key == ord('F'):  # the figlet font of the menus, on or off
                    CONF.FIGLET = not CONF.FIGLET
                elif key == ord('?'):  # the banner with all the keys (UI.help_banner)
                    keyboard_state.help = True

    return exit_roto


def execution(screen_state: TYPE.ScreenState, keyboard_state: TYPE.KeyboardState,
              active_scope: TYPE.Scope):

    # TODO: move keyboard execution to the active screen
    ## and re-think the scope activation/execution
    ## now: exec_child when there are child
    ## or exec_own when there are no child
    if keyboard_state.enter is True:
        active_scope.exec_child(*screen_state.scope_exec_args)
        return
    if keyboard_state.esc is True:
        # exec_esc is not a method but a property
        # should i create a method to call it?
        active_scope.exec_esc(active_scope, *screen_state.scope_exec_args)
        return

    if keyboard_state.moveUp:
        active_scope.cursor -= 1
        screen_state.selection = -1
    if keyboard_state.moveDown:
        active_scope.cursor += 1
        screen_state.selection = 1
    # flipped for block_band
    if keyboard_state.moveLeft:
        active_scope.cursor_x += 1
    if keyboard_state.moveRight:
        active_scope.cursor_x -= 1


def default_execution(screen_state: TYPE.ScreenState, keyboard_state: TYPE.KeyboardState,
                      active_scope: TYPE.Scope):

    # TODO: move keyboard execution to the active screen
    ## and re-think the scope activation/execution
    ## now: exec_child when there are child
    ## or exec_own when there are no child
    if keyboard_state.enter is True:
        active_scope.exec_child(*screen_state.scope_exec_args)
        return
    if keyboard_state.esc is True:
        # exec_esc is not a method but a property
        # should i create a method to call it?
        active_scope.exec_esc(active_scope, *screen_state.scope_exec_args)
        return

    if keyboard_state.moveUp:
        active_scope.cursor -= 1
        screen_state.selection = -1
    if keyboard_state.moveDown:
        active_scope.cursor += 1
        screen_state.selection = 1
    # flipped for block_band
    if keyboard_state.moveLeft:
        active_scope.cursor_x -= 1
    if keyboard_state.moveRight:
        active_scope.cursor_x += 1


def block_band_execution(screen_state: TYPE.ScreenState, keyboard_state: TYPE.KeyboardState,
                         active_scope: TYPE.Scope):

    # TODO: move keyboard execution to the active screen
    ## and re-think the scope activation/execution
    ## now: exec_child when there are child
    ## or exec_own when there are no child
    if keyboard_state.enter is True:
        active_scope.exec_child(*screen_state.scope_exec_args)
        return
    if keyboard_state.esc is True:
        # exec_esc is not a method but a property
        # should i create a method to call it?
        active_scope.exec_esc(active_scope, *screen_state.scope_exec_args)
        return

    if keyboard_state.moveUp:
        active_scope.cursor -= 1
        screen_state.selection = -1
    if keyboard_state.moveDown:
        active_scope.cursor += 1
        screen_state.selection = 1
    # flipped for block_band
    if keyboard_state.moveLeft:
        active_scope.cursor_x += 1
    if keyboard_state.moveRight:
        active_scope.cursor_x -= 1


def heatmap_execution(screen_state: TYPE.ScreenState, keyboard_state: TYPE.KeyboardState,
                      active_scope: TYPE.Scope):
    """Only enter and esc: ELEMENTS.create_time_heatmap reads the other keys itself.
    esc in square mode goes back to column mode"""
    if keyboard_state.enter is True:
        active_scope.exec_child(*screen_state.scope_exec_args)
        return
    if keyboard_state.esc is True:
        view = active_scope.data.get('view')
        if view is not None and view.mode == 'square':
            view.mode = 'column'
            return
        active_scope.exec_esc(active_scope, *screen_state.scope_exec_args)
