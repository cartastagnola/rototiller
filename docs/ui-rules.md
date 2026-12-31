# UI rules

Rules for building or changing a screen, so every view looks and behaves the same.
Check a new or changed screen against this list before it is done. Each rule names the
helper to use and a screen that already follows it.

Screens are functions in `src/SCREENStiller.py`; the elements (tabs, buttons, banners,
prompts) are in `src/ELEMENTStiller.py`. See [Architecture](architecture.md) for scopes
and the main loop.

## 1. Title

The screen title is `ELEMENTS.create_text_double_space(...)` at `UIgraph.Point(1, 1)`,
with the `xch` color pair. A short status (counts) can go on its text row, after it; longer
status goes in a table (rule 20), not in lines under it.

Example: `screen_cache_db`, `screen_services`; `screen_puzzles_all` (status next to it).

### Tags beside the title

What the screen shows is said in boxes on the title row, after the title: the **tags**. Draw each
one with `ELEMENTS.create_tag(scr, screenState, x, y, text, kind)`: the kind gives the color
(rule 15), so a tag is told apart by its color, not only its text. The kinds, in this order:

| Kind | Says | Color |
| --- | --- | --- |
| `value` | the address, the coin id, the counts: what is shown | white on `tab_softer` (`tag_value`) |
| `type` | what it is: `type XCH`, the puzzle name | white on `azure_up` (`tag_type`) |
| `not known` | the type cannot be known yet: `no spent coin`, `...` | `gray` on `tab_soft` (`tag_not_known`) |
| `held by` | who holds it: `in vault`, `pool contract` | dark on `light_azure` (`tag_held`) |
| `flag` | something to notice, last: `hinted` | dark on `yellow_bee` (`header`) |
| `ok` | healthy / good state: `free 120 GB` | white on `chia_green` (`xch`) |
| `danger` | critical state: `free 4.2 GB` | white on `red` (`error_white`) |

Only the title is green. A tag that does not fit goes on its own row under the title (the long
`value`), or is left out. The work in the background is never a tag, nor a status beside the title:
the loading line of the header shows it (`| <thread name> - loading...`, the threads of
`screenState.running_threads`), so a thread has a name that says what it reads.

Example: `screen_address_viewer`, `screen_coin_record`, `screen_puzzles_unknown_mods` (the counts).

## 2. Tabs touch the content below

A tab selector (several lists or views in one screen) sits right on top of its table,
so the two look like one element. The first element under the tab titles is **always a table**
(`create_table`): never text, a button or empty space. A tab that shows a state (a scanner, a
job) starts with a table of properties, `property` and `value` (`SCREENS.tab_properties`), and its
buttons and other tables come under it.

- the table starts 2 lines under the tab titles; when a table moves right (the lines on the left of
  the coins table of a bundle, `a`), its tab titles move with it;
- the tab titles are drawn **after** the table, so the `▀` line under the selected tab
  replaces the table's top border;
- the selected tab uses `xch`, the others `title`;
- ←→ on the main scope switch tabs: the selected tab is `main_scope.cursor_x % n`; in a screen
  with tabs and rows of buttons (2d selection, rule 4), `SCREENS.tab_from_arrows` keeps the tab:
  ←→ switch it when the selected row has one element, and move between the buttons of a row
  (`screen_services`);
- draw the titles with `ELEMENTS.create_tab_titles`: when they do not fit the width they
  scroll, the selected one always visible, and a fade touches them on the side where there are
  more out of view: on the right of the last one, on the left of the first one (the titles then
  start after it; else the first title starts with the table) (`ELEMENTS.TAB_FADE`). It is 3
  columns from gray next to the titles to white, in half blocks (`▄ █ ▀`), as tall as the tabs:
  from the half of their first row to the half of the table's top border. The terminal draws
  half blocks aligned with the tabs; a glyph of the font (`◣`) has another size in every terminal.
- a table without tabs can carry labels of one row, on the row right above its top border (the
  border stays as it is under them): on the right its state,
  in `title`, ending at the table's last column (not on the half column of its frame) (the live
  log: `following`, `stopped | N new lines`; while it searches, what it found before them, with
  its bar while it runs: `██░░ 19%  2,675,626 found, newest 10,000 shown | stopped`); on the left, in lowercase, the title of what it
  shows when it is not only its usual content, dark on white (`filter_match`: the live log's
  `search results: <text> | enter: open in the log`, it says what enter does, the one hint in a
  body, rule 3; then `from the search: <text>` on the line opened; from a fork, the fork and its
  reorg). The spend bundles views (patterns, all spend bundles, watch later) carry them too: at the
  right `N found` (`, the newest N shown`, `reading the bundles...`, `reading the coins...`, and the bar
  of a slow search with what it found so far, as in the live log), at the left
  `search results: <text>` while the `search:` has text and `filtered: N column filters` with only
  column filters. A warning about what the table holds is a left label too, red on white, not bold
  (`error_label`): the mempool's totals while the node syncs, `the node is syncing, the mempool
  stays empty until it is synced`; the mempool's transactions, while the `search:` has text:
  `search results: <text>` and `N of M found` (`SCREENS.table_labels`).
- when the rows of a table have more than one color, a legend above its right end says what they mean: a `■` in
  the color and its label in white, as in the heat maps, on the text row of the tabs; not drawn when it
  does not fit beside them (`ELEMENTS.create_table_color_legend`, or `color_legend` + `table_scope` on
  `ELEMENTS.create_tab_titles`; both align automatically to the table's drawn right edge, also when the
  table is in a `derwin` with gutters; the CATs: `■ 2 sources   ■ 1 source`).

Example: `screen_address_viewer` (inbound / outbound / puzzle / CAT / NFT / other, details and
lineage for a singleton, scrolls at 80 columns), `screen_puzzle_detail` (pages), `screen_coin_record` (coin / puzzle / solution),
`screen_services` (every tab starts with a table; the states as tables of properties).

## 3. No help text in the body

Shortcuts and hints go in the footer, never in the screen body:

```python
screenState.footer_text += "| delete address=d "
```

- format: `| action=key`;
- add it only while the shortcut works (e.g. only when the table is the active scope);
- the footer is rebuilt every frame, so add the text every frame.

The footer is one line: the keys of the screen first, then the keys of every screen
(`move`, `open`, `back`, `quit`, `help`), cut with `▶` at the edge (`UI.footer_line`). A screen
never needs a second footer line: `?` opens the keys banner, with all of them.

### The keys banner (`?`)

A screen does not draw it: `UI.help_banner` builds it from two things the screen gives every
frame, and the same look holds for every screen.

```
      keys

       current screen                                    ← title: white bold on chia green (xch)
        ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄
         mempool blocks: an estimate …                  ← notes: white on tab_even_softer,
           the next lines of a note, indented              half blocks above and under; the
                                                           keyword before ': ' on chia green
        ▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
        ▐ctrl ←→      ▌  next tx block                   ← key: white bold on tab_even_softer,
        ▐home or 0    ▌  go to peak                        what it does: chia green

       every screen                                      ← the general keys (UI.HELP_GENERAL)
        ▐←↑↓→ hjkl    ▌  move
```

All on the banner's background (`copy_banner`, white on `tab_softer`): no rows dark and light,
they would mix with the tables behind it.

**1. The keys: the footer.** Every `| action=key` of `screenState.footer_text` is a line of
"current screen": `key` in the key column, `action` beside it. An item without `=` goes in the
key column alone. So a key is in the banner exactly while it is in the footer: add it only
while it works (rule above). Write the key as the user presses it (`ctrl ←→`, `home or 0`,
`enter`), the action short and lowercase (`next tx block`).

**2. What is not a key: the notes.** How a table is ordered, what a number means, what is an
estimate: a note, at the top of "current screen", never in the body of the screen:

```python
screenState.help_notes.append("a mempool block: its transactions, the highest fee per cost first")
```

- lowercase, no full stop, like the footer; one note per thing to say;
- a hint, not an explanation: a few words, one line if it can (the docs explain);
- start it with its keyword and `: ` (`memo: what the parent wrote…`): the banner draws the
  keyword, up to 30 characters, white bold on chia green (`xch`), so the eye finds the notes by
  their keyword;
- a legend (each word and what it means) is a table: `TYPES.HelpTable(title, [(keyword,
  meaning), ...])` in `help_notes`, its keywords on green in a column, the meanings beside them;
- a screen with tabs gives the notes of the tab shown only (the coin view: `coin_record_help`);
- only while it is true (the mempool block note only while a mempool block is selected);
- a long note wraps at 72 columns (`UI.HELP_NOTE_WIDTH`), or the screen's width, the next
  lines indented;
- like the footer, `help_notes` is emptied every frame: append it every frame.

**3. What the banner adds by itself.** What an element explains comes with the element, so a
screen never writes it: a `search:` prompt of a screen (`search=True`, `create_prompt`) adds its
section, named after its label, "search" (`UI.HELP_FILTER`, how to write a filter: and,
or, not, exact text, the groups, any case and part of a word; the same for every filter) through
`screenState.help_sections`, rebuilt every frame like the notes (the footer's filter help or
`filter` key bring a "filter" section too). What else a search finds goes first in its section, as
keys, not as a note: the screen adds the lines (`screenState.help_sections['search']`, the bundle
lists: `xch1…` a whole address, `64 hex` a bundle hash, a coin id or a puzzle hash; what does not
work with them is a note: `no and, or, not`); a table that highlights what a filter found adds how
to read it at the end of that section (rule 19). And the
"every screen" section (`UI.HELP_GENERAL`). A key of every screen goes there, not in the footer
of each screen.

**Size.** 6 empty columns on each side and 2 empty rows above and under the content
(`UI.HELP_MARGIN`). Taller than the screen, "every screen" goes in a second column when it fits
the width, otherwise the banner scrolls with ↑↓ and page up/down (`UI.HELP_PAGE`), `▲ N more`
and `▼ N more` saying what is out of view, and the footer says `scroll=↑↓ pgup pgdn`. Any other
key closes it, a resize does not.

Example: `create_tab` (`| copy=y`), `screen_cache_db` (`| delete address=d`), `screen_blocks`
(the keys of the band and two notes: the mempool block estimate, the order of a mempool block).

## 4. Focus and navigation

- Enter goes into an element (a list, a button), esc goes back to the parent scope.
- When a screen has more than one element (tabs, buttons, a table), the main scope is
  active when the screen opens; the user moves to an element with the arrows and enters it.
  Do not activate a list on open (`list_tab_scope`) in such a screen: the list would take
  the arrows, and the other elements (e.g. the tab switch) stop working.
- `list_tab_scope` is only for screens whose only element is one list.
- The selection is always 2d: `main_scope.update_2d()`, so ↑↓←→ follow the place of the
  elements on the screen (↑↓ the rows, ←→ the elements of a row), whatever order they were made
  in. `update()` cycles through them in creation order: an element made later (a button shown by
  a choice, a button whose label changes, which makes a new scope) goes to the end, and ↓ jumps
  over the screen. Elements side by side are on one row of the selection only when their
  `base_point` has the same `y`: a button's is its text row (`pos.y + 1`), so a prompt next to it
  goes on that row (`screen_live_log`, `screen_splash_saved`). Older screens with `update()` are
  fixed when they are reviewed.
- In a table, ↑↓ move one row and go round at the ends (`TableLook(cycle=False)`: they stop
  there; a chunk loader stops by default); page up and page down move by the visible rows and
  stop at the ends; 0 or home go to the first row (in a log, the newest line is the last one:
  `TableLook(home_last=True)`, `0` goes there and the footer says `last=0`; its ↑↓ stop at the
  ends, `cycle=False`, as in the live log); the title of a
  section is skipped (rule 16). A log that follows its new lines (the live log) follows again
  from its last line: `0` or home on the table while it is only selected (not entered) goes there
  and follows (`| follow=0`); in the table the footer says `| follow=0 then esc`.
  A heat map zooms with `i` and `o` also while it is only selected (`| graph=enter | zoom=i o`),
  without entering it (`create_time_heatmap`).
  Home comes from `KEYBOARD.escape_sequence` when curses does not know its sequence (in tmux).
- A screen with a search prompt: `/` or ctrl-f moves the focus to it from anywhere in the
  screen, and the footer says `| search=/` while the focus is elsewhere (named after the
  prompt's label)
  (`create_prompt(..., search=True)`). One search prompt per screen.
- A search prompt over a table filters it while the text is typed, and its label is always
  `search:`, whether it only filters the rows (the mempool, trading, CATs) or searches more
  than the table shows (the live log, the whole log; all spend bundles and watch later, a coin or
  an address the rows do not show);
  enter in the prompt goes to
  the table, on its selected row, so ↑↓ move through the results
  (`custom_scope_function=scopeAction_search_to_table(tab_name)`, the screen keeps the row count
  in `main_scope.data[f"{tab_name}_rows"]`); without rows it goes back to the screen.
- Every `search:` prompt of a screen reads the same text (`UTILS.parse_filter`, `filter_match`, imported by
  ELEMENTS; in UTILS so the processes of the log search use them without curses), case
  insensitive: words separated by spaces must all be there (and); `|` splits the text in groups
  and one group is enough (or); `-word` must not be there (not), in its group; `"some words"` is
  one exact text, spaces included (an unclosed quote runs to the end). `warn | error -rpc` is
  warn, or error without rpc. While the prompt is active the footer says how
  (`ELEMENTS.FILTER_HELP`: `| and=space or=| not=-word exact="words"`).
- A text field's error (`valid_data` false: its short message at the end of the field) stays
  until its text changes, also while the cursor is in it (`create_prompt`).

Example: `screen_cache_db` (button + table),
`screen_known_cats` and `screen_trading` (search prompt + table), `screen_live_log` (a column
drop-down and a `search:` prompt on one row, the drop-down 3 columns after the right line of
the prompt, `update_2d`, + table).

## 5. Destructive actions ask for a confirmation

Deleting or clearing data always goes through a confirmation banner:

```python
banner_scope = ELEMENTS.confirm_banner_scope(screenState, parent_scope, 'my_banner')
banner_scope.cursor_x = 1  # cancel is selected when the banner opens
screenState.activeScope = banner_scope
...
# every frame, after the rest of the screen, so the banner is on top
if ELEMENTS.create_confirm_banner(win, screenState, parent_scope, 'my_banner', lines, 'delete it'):
    ...  # confirmed
```

- the first line is the question, the next lines say exactly what is lost (counts, sizes)
  and what happens after (e.g. "it is not followed anymore");
- `cancel` is selected when the banner opens, esc cancels too.

A banner that asks before something that loses nothing (quit) is not red: confirm is `orange_ee`
(a warning), cancel green, both with dark text (rule 15). A third button between them (`extra_text`, it returns `'extra'`) is
for a second way to confirm: the quit banner's `turn everything off`, when a roto started the
service, in `red` with white text (`C_extra`, `C_extra_text`): it stops the service, not only roto; cancel is then `cursor_x = 2`.
`create_confirm_banner(..., fit=True)` makes a banner
as wide as its content and a quarter of it more on each side, with one row above and one under.

Example: `screen_cache_db` (clear cache, delete address); the quit banner (`UI.interFace`).

## 6. Slow work runs in a thread

Anything that can take more than a frame (DB queries on big tables, RPC calls, deletes,
VACUUM) runs in a daemon thread, added to `screenState.running_threads`:

- show first whatever is available, then do the heavy work, which has to be as fast as possible too: the first
  coins of an address before their count (`WDB.DataChunkLoader`, `count_later`), the names of the CATs before
  their prices (`screen_cats`);
- while it runs, do not let the element start it again: keep action buttons in place grayed out
  (`create_button(..., disabled=True)`) so buttons never appear/disappear or shift layout, and say
  `doing X...` in the screen's table of properties (a row `job`, rule 20);
- when it ends, show the result (or the error) there too (a row `last action`), and reload the
  data it changed;
- the thread writes its state in `scope.data`, the screen only reads it;
- a thread is not enough for a call that holds the GIL until it ends (the Rust disassembler, 3 s for a
  code of 70 KB): the drawing stops too. It runs in a process (`PUZ.disassemble_puzzle`).

The helpers of `SCREENStiller.py`: `_start_screen_thread` starts a named thread and adds it to
`running_threads`; `reload_in_thread` reads a screen's data again every few seconds (one read at a
time, the error in a key of `data`); `_start_data_job` runs a job (`start_cache_job`,
`_storage_job`, `start_scan_job`).

Example: `screen_cache_db` (`start_cache_job`, stats loading).

## 7. Layout

- Leave the footer line free: a table's height is at most
  `main_win_size.y - pos.y - 2`.
- The screen must work at 200 columns; long values get a column width, they do not
  push the other columns off the screen.
- The screen must also render at the minimum terminal size, 80 columns × 24 rows (below it
  the main loop shows the "dinky puppy terminal" screen, `src/UItiller.py`). Keep the same
  layout at every size: fewer rows in a table, narrower columns, labels dropped when they do
  not fit. A different layout for small terminals is an exception, only when the screen is
  much worse without it. Example: `screen_blocks_vdf`, whose full graph needs 52 rows
  (`VDF_FULL_FROM_ROWS`): below that it shows a compact graph, and below 33 rows
  (`VDF_TABS_FROM_ROWS`) the tabs under it open with enter.
- Elements side by side adapt to the window: each goes on the right of the one before when it
  fits, else at the start of the next row (`flow_places`; the buttons of the search in the full
  node menu, `screen_full_node_search`). A button that appears (e.g. after a choice) goes on the
  right of the one it belongs to, not under it, when there is space.
- Keep one empty line between blocks (title, status, buttons, table).
  Not between a prompt and the table it filters or searches: they are one block, the labels of
  the table right under the bottom row of the prompt (`screen_live_log`, `screen_mempool`, the
  spend bundles views).

## 8. Labels

Titles, tab names, buttons and messages are in plain English, short and lowercase
(tab titles may be uppercase, like `INBOUND coins`).

## 9. The selection frame: a bottom line and a right line

A table or a graph that can be selected shows it with a frame on its bottom and right side, drawn
only while it is selected:

- the bottom line is `▀` along the whole width, the right line is `▌` along the whole height,
  joined by `▘` in the corner;
- color: `win_selected` (white) when selected (enter goes into it), `body` (green) when active
  (the keys go to it);
- when it is not selected, nothing is drawn there (spaces), so only one element is framed.

A search prompt with a dropdown (`create_prompt_dropdown`) opens the dropdown only when the
search has text, right under the box of the text field (after the `search:` label), so its first
column starts under the typed text. While it is open the text field is as long as the dropdown,
and the prompt's selection line goes around both: down their right side, then under the
dropdown and the label, on one row. Under the label, down to that line, the background is
`tab_soft` on every row. The
dropdown rows have the colors of a table: `tab_soft` and `tab_dark` alternating, the selected
row `tab_select`. A selector (choose one item of a long list, `search=False`) is the same field
with its own label (`asset:`), not the search of the screen (one per screen, rule 4): enter on
an item chooses it, the field keeps its name and the focus goes to the table it filters.

The selection line of the name field of a name banner goes around its `save … >` too (rule 21).

A text field can have a **hint** (`create_prompt(hint=...)`): what it accepts, the fewest words,
`mid_gray` inside the empty field, where the text goes. It goes away as soon as enter goes into
the field, and comes back when the field is left empty. It replaces a line of explanation above
the field (rule 20). Example: the search of the full node, `address, puzzle hash, coin id, …`.

Example: `create_tab` (tables), `create_time_heatmap` (graphs), the asset selector of the
offers view (`create_prompt_dropdown`, `screen_splash_saved`).

In a graph, the selection is shown on these lines: the part of the bottom line under the
selected columns is white, the row of column labels right above the grid is dark on white over
the same columns, and in square mode the right line is white on the selected row. They are drawn
also when the frame is not, so the axes hold only their labels. With tabs
above a graph, the tabs have 3 rows and the half line under them (`▀`, `tab_dark_bg`) goes on to
the right end of the graph, which starts right under it.

## 10. Few labels on the axes

An axis shows only a few round labels. The passing of time is shown by two alternating shades,
not by more labels:

- the columns alternate by the hour, day or month (`HEAT.COLUMN_BAND`): the shade goes into the
  graph and on the column labels;
- there is no y axis legend: the graph starts at the left end;
- the bands on the axes alternate the tab background (`tab_soft`, the default `no_data` of a
  heat map style) and the same color made lighter by `HEATMAP_AXIS_LIGHTNESS`, with white text;
  the graph background (the squares without data) alternates the same two colors by column band;
- the column labels are two rows of bands: the bigger unit on top (`HEAT.TOP_BAND`, e.g. the
  day of the hours) and the column bands under it. A label is short (2 digits on the column
  bands) and stays inside its band with a space after it: when it does not fit, it is not drawn;
- a top label repeats only what changes: on the 6m scale it is the hour (`14h`), with the day
  on the first label (`11-02 21h`); the label where a day starts is only the day (`11-03`);
- the names of all the scales, the length of their macro column, are on the row of the tab
  titles above the graph, at its right end: ` year  month  day  hour  24 minutes `, bold, white
  on the tab background (`title`), the selected scale white on green (`xch`); no half line above
  them, the row under them in the tab background: they control the graph, so they touch it,
  like a tab its content. They end at the right line, which goes up to their top row while the
  graph is selected (without the frame, the tab background takes its place);
- on their left, on the same row and each after a gap of 2 columns: the color legend (a `■` in
  the color and its label in white, the zero color named after what is counted, `no warnings`,
  the last color with its value, `busiest 1,234`, or `3+` on a fixed scale or when the last
  color is a quantile of the cells and the busiest ones are above it),
  then the value of the selection (`warnings: 12 | column 6m, square 2.1s`). Both are white on
  the tab background; they only describe the graph, so under them the half line of the tabs
  (`▀`, `tab_dark_bg`) stays, a gap between them and the graph, like the labels above the live
  log table. Without space (they
  stop 2 columns after the tabs) the value loses its column and square part, then it is not
  drawn, then the legend. There is nothing under the graph: no selection line, no legend.

Enter on a cell (or a selection of cells) opens the heatmap selector, the same screen for every
heat map (`screen_heatmap_selector`): the title, a state row (rule 20) with the `time` of the
cell and what it holds, then a table of the things of the cell; enter on a row opens it. A heat
map gives it a `HeatmapSelector` (its title, state, table columns, row action and, when the
rows are read from disk, a load done once in a thread), not a screen of its own. The reference is
the reorg selector (`REORG_SELECTOR`); the event selector of the errors and warnings heat map is another.

Example: `create_time_heatmap`, `screen_heatmap_selector`.

## 11. Changing the rows of a table: edit in the table, delete mode

A table whose rows can be changed has its actions as buttons above it (`new value`, `delete`)
and a one line strip right under its selection line (`ELEMENTS.create_action_strip`, drawn every
frame) with what is going on: the result of the last action, why a row can not be deleted, the
save and cancel of an edit.

- while its data is not ready (e.g. the classifications, computed in a thread the first time:
  `SCAN.CATALOG.classifications_ready`), the table is empty and the top right of the title row
  says what is being computed (`classifying the puzzles: 406 of 1,227`);
- enter on a row opens it for an edit, in the table: an empty line above and below it, the
  three lines on the other background of the table (`create_tab(background_like=...)`); the
  opened row is drawn again with wider columns (each 2 more, the fields 1 to the right, less if
  the row would go past the right edge), so a long text fits; the
  cells that can be changed are text fields on the background the row had, the columns that can
  not are gray;
- ←→ move a frame from cell to cell (`ELEMENTS.draw_cell_frame`, the selection frame of rule 9
  around one cell); enter edits the cell in a text field drawn on it (the text field of
  `create_prompt`, in its colors, as in every other prompt) (a list value, like a
  role, goes to the next value instead), enter keeps the text, esc puts back the old one (a new
  row is filled cell after cell: it opens with the first cell in edit, enter goes on to the next
  one, after the last one to save); ↓
  goes to save and cancel in the strip (`ELEMENTS.action_strip_scope`); esc out of the edit is
  cancel;
- `delete` goes into the table in delete mode: the selection frame and the selected row are red
  (`create_tab(P_frame=..., P_row_select=...)`), the rows that can not be deleted are gray and
  the strip says why; enter on a row opens the confirmation banner (rule 5); esc leaves the
  delete mode, so does the end of the banner.

Example: `screen_puzzle_list` (main menu → lists test).

## 12. A panel for the options of a button

A button that shows more controls (e.g. `filters`) opens them in a panel right under it: one
background the whole width of the screen, as high as the buttons (3 rows), in the color of a
boolean button that is on (`dark_green`), the buttons drawn on it (`C_background` of
`create_button` and `create_button_menu`); a text field on it is on the screen background. The
button goes on into the panel: its lower row is in the panel color (not while it is selected:
its selection line stays there). Draw the drop-downs above the panel last (`only_init`), so an
open list goes over it.
What the controls changed stays visible when the panel is closed, next to the button
(e.g. the filters in use): a strip in the button's color after a gap of 2 columns, as long as its
text and one column before it.

Example: `screen_puzzles_all`.

## 13. A menu says where it is

A menu (`factory_menu`) shows its own name with its number in the parent menu, as the item is
written there (`2 - lists`; not the whole path, too long; nothing on the main menu), in a
mid gray (140, 141, 137: between `gray` and `dark_gray`), bold, in the size of the items (the
figlet font when the menu uses it), above the
items with one empty line, 9 columns to the left of them. Only the items are centered: the title
goes above them; its rows are kept free when deciding how many big items fit, so it is always in
their size (the small font only if it is too wide).

The numbers of the items are right aligned (` 9 - …`, `10 - …`: a space is as wide as a digit, also
in the figlet font). A menu longer than the screen scrolls, the window follows the selection in one
step; `▲ N more` above the first item and `▼ N more` under the last one, in the title's gray, say
how many are out of view.

When the visible items move, the menu calls `redrawln` on its rows. Otherwise ncurses sees the
same lines on other rows (it compares only the characters) and scrolls the terminal, and a band
as tall as an item flashes in the selection color. Any view whose rows move up or down as a block
can have the same flash: check what ncurses sends for scroll sequences (`ESC[top;bottom r`,
`ESC[S`, `ESC[T`, or a line feed on the bottom row of a scroll region).

The same happens when many lines have the same characters and differ only in color (a heat map
grid), and one of them has a character the others do not (a `◀` marker) that moves up or down:
mark a cursor or a selection with color only, never with a character that is on one line only.
`idlok(False)` does not stop the scrolling.

Example: every menu (`factory_menu`, `menu_select_def(title=...)`), and every table
(`create_tab`: when its first visible row changes, the old selected row flashed green one row
away from the new one).

## 14. Every table can be copied

Every table has the copy: `y` on its selected row opens the copy banner, which copies one cell of
the row or all of it, the cells with a tab between them (`| copy=y` in the footer while the
table is active).

- use `ELEMENTS.create_table` (rule 16): it has the copy built in, and the main loop draws the banner over the
  screen (`screenState.pending_action`), so a screen needs nothing more;
- the banner shows the whole row, also the columns the screen has no room for: put the values a
  user wants to copy (ids, hashes, fingerprints, addresses) in the row, at the end when they do
  not need to be read on the screen; a long value is shortened in the banner, copied whole;
- a table drawn without `create_table` needs its own copy with the same banner
  (`ELEMENTS.create_copy_banner`).

Example: `screen_spend_bundles` (BUNDLES: the bundle hash at the end), `screen_address_viewer`.

## 16. Tables: `create_table`

A table is `ELEMENTS.create_table(win, screenState, parent_scope, name, source, look, pos, size,
keyboardState, activation)`: what it shows and how it looks are two objects, so a call reads
by name.

```python
ELEMENTS.create_table(win, screenState, main_scope, "coins",
                      ELEMENTS.TableSource(rows, keys, colors),
                      ELEMENTS.TableLook(legend, widths=[None, 15, None], cycle=False),
                      pos, UIgraph.Point(width, height), keyboardState, open_coin)
```

- `TableSource`: `rows` (or columns, with `transpose=True`), `keys` (one per row, given to the
  activation on enter), `colors` (the text color of each cell, or None); or `loader`, a
  `WDB.DataChunkLoader`, with its `parser`.
- `fixed=True` in `TableSource`: the list of rows never changes, other rows come as another list. For a
  table of thousands of rows: the screen makes its rows once and keeps them, and the table looks only
  at the ones on the screen (`screen_spend_bundles_all`, the code of `screen_unknown_mod_detail`).
- `sort_keys` in `TableSource` (opt-in, ignored with a `loader`): one tuple of raw sort values per
  row (one per column; numbers, texts or `None`, which always goes last). While the table is active,
  `s` moves to the next column (numbers start from the biggest, texts A to Z), `S` reverses the
  direction; `▲` / `▼` marks the sorted column in the legend and the footer says `| sort=s | reverse=S `.
- `TableLook`: `legend`, `widths` (fixed or None per column), `max_widths` (hard upper cap in characters per
  column that never expands even when space is left), `formatters`, `background_like`,
  `P_frame` and `P_row_select` (rule 11), `cycle` (rule 4), `row_height` (the lines of a row, its
  text on the middle one), `half_rows` (a row 2 lines tall: its text line with half a line above
  and half below, `▄` and `▀` in the row's color, one line more after the last row; the rows start
  on the dark shade, so the half lines of the first one show on the table background),
  `highlight` (the words a filter found, `ELEMENTS.filter_words`: dark on white in the cells,
  the `<...>` of a cut cell when they are in its hidden part, rule 19), `cell_attrs` (a curses attribute
  per cell: the underline of a link, rule 17).
- A row that does not fit whole in the table's height is not drawn (it would go past the
  window and crash): give a table at least its legend (3 rows), one row and its end line. With
  less room the table is not drawn at all: check the screen at 80×24 (rule 7).
- The table is as wide as its window from `pos.x`: to put two side by side, give each a window
  (`win.derwin`). The columns that do not fit come with ←→ in the table (the first one always
  shows): hiding columns is fine, as long as the table says so. The legend shows `❮` after the
  first column when columns are scrolled out there, `❯` at its right end when more columns are
  on the right, both white bold, and the footer says `| columns=←→` while the table is active and has columns out
  of view (`TableColumns.hidden_left`, `hidden_right`).
- The table decides when to cut a value, never the screen: a row holds every value whole (no
  `[:16]`, no `short_hex`), the table cuts it to its column (`<...>`) and `y` copies it whole. A
  screen only gives a column a width (`widths`), and only for text; an id needs none. A name
  with a short id in it (`<puzzle> 1a2b3c4d`, a watchlist name or `xch1abcd…12345`) is a label,
  not an id: it stays as the screen writes it.
- A column of ids (a hash, a coin id, a puzzle hash, an address: `ELEMENTS.ID_TEXT`) without a
  width is `ID_COLUMN_WIDTH` (15) wide, cut with `<...>` (`ELEMENTS.id_columns`); like a fixed
  width it grows up to the whole id when all the columns fit, so a wide terminal shows it whole
  and a narrow one shows more columns. The copy (`y`) takes it whole. A column of text has no such
  rule: each screen chooses its width (`widths`). Example: `screen_address_viewer` (inbound,
  outbound, the asset id of CAT, the launcher of NFT, the lineage), `screen_mempool` (the bundle
  hash).
- A section: a row whose first cell is a `TableSection` is its title, white bold; ↑↓ skip it
  and `y` copies nothing. The titles right above the visible rows come into view while the
  selected row stays visible (`table_window`), so a title that is the first row of the table
  shows again on the way back up. `TableSection(title, tree=True)` draws the rows after it, up to the
  next section, as its branches (`│`, `└` on the last one), only on screen: a copy has the
  plain name. `TableSection()` (no title) is a gap between two parts of the table.
- An empty table shows `empty table` and enter does nothing on it.

`create_tab` is the old signature (positional arguments) over `create_table`: new code uses
`create_table`, the screens move to it one at a time.

Example: the block details (`screen_blocks`, a gap and the reward chain block as a tree), the
colors screen ("elements": a section, rows 3 lines tall).

## 17. Links: a row that opens something is underlined

In a table where some rows open something and others do not (a table of properties: the coin
record, the block DETAILS), the value of a row that opens something is underlined, and only those
rows react to enter.

- The footer says what enter opens while such a row is selected: `| open block=enter`,
  `| open coin=enter`, `| open address=enter`, `| open puzzle=enter`, `| open DID=enter`; on
  another row it says nothing.
- What opens: a height, the block (in the blocks screen the band moves there; from another screen
  a blocks screen opens on it, on the tab of the coin with its row selected); a coin id, its coin
  record; an address or a puzzle hash, the address viewer; a puzzle (its layered puzzle
  fingerprint), the puzzle view, only when it is in the catalog; several puzzles under one name
  (a row of the block PUZZLE TYPES), the list of their coins to choose one
  (`screen_block_puzzle_coins`, footer `| choose puzzle=enter`); a singleton (an NFT's owner DID),
  the address viewer of its current coin, on its DETAILS tab (`open_singleton`).
- Nothing to open, no link: the spent height of an unspent coin, the parent of a reward coin.
- Enter on a row without a link does nothing. Esc comes back to the row it left.
- A list where every row opens the same thing (a watchlist, the coins of a block) has no
  underline: its footer says `open=enter`.
- The link is the key of the row (`TableSource.keys`): `('block', height, tab, coin id)`,
  `('coin', coin id)`, `('address', address or puzzle hash)`, `('puzzle', layered puzzle
  fingerprint)`, `('puzzle_coins', name, height, coins)`, `('singleton', launcher id, puzzle
  type)` (the footer says `open <puzzle type>`) or None. `SCREENS.open_link` is the
  activation, `link_cell_attrs` the underline, `link_footer` the footer.

Example: `screen_coin_record` (COIN tab: the heights, the parent, the puzzle hashes and addresses,
the hint, the owner), `screen_blocks` (DETAILS: the farmer and pool puzzle hashes, the previous
transaction block; PUZZLE TYPES: a type that is one puzzle of the catalog, or several puzzles), `screen_address_viewer`
(PUZZLE: the puzzle type and name; DETAILS: the coins, blocks, addresses and the owner DID).

## 18. XCH amounts: XCH when it reads, else mojos with ω

An amount of XCH (a coin, a fee) is one value, `UTILS.human_amount`: in XCH with 3 decimals when
it is at least 0.001 XCH (`1_234.5`, `0.25`), `<>` at the end when decimals are hidden
(`0.001<>`); the hidden decimals are cut, never rounded up (49.9999 XCH is `49.999<>`, not
`50`); below, in mojos with `ω` (`3_513_303 ω`, `50 ω`). The values are padded so the units
line up in a column. The column title has no unit (`fee`, `amount`): each value says its own. An
amount not known is `-`. A table of properties that is about one coin can show the exact amount
too (`UTILS.xch_amount`, every decimal) beside the mojos. An amount written with a fixed number of decimals (a
balance, a fee in a status line) uses `UTILS.xch_cut`, which cuts them too.

Example: `screen_mempool` (the totals `total fee` and `fee per block`, the `fee` of every
transaction, also in the mempool block of `screen_blocks`), `screen_address_viewer` (INBOUND and
OUTBOUND, `amount`), `screen_spend_bundles`
(PATTERNS `median fee`, BUNDLES and WATCH LATER `fee`), `screen_blocks` (SPEND BUNDLES `fee`);
`screen_coin_record` (`Amount XCH`, `Amount mojo`: one coin, exact).

## 19. A filter shows what it found

A table under a `search:` prompt highlights, in every cell, the words the filter found, as `/`
does in vim: `TableLook(highlight=ELEMENTS.filter_words(groups))`.

- the found text is dark on white (`filter_match`, rule 15), bold; case-insensitive, like the
  filter; the negated words (`-word`) have nothing to show;
- when the found text is in the part of a cell that does not fit, the cell's `<...>` is
  highlighted instead, so the row says why it is there;
- a filter or search that looks in one column highlights only that column
  (`TableLook.highlight_columns`): the live log's search results with a column chosen;
- the live log's `search:` results highlight the same way (the opened log does not);
- a table with `highlight` (an empty list too) adds how to read it to the keys banner by itself
  (`ELEMENTS.HIGHLIGHT_NOTE`, rule 3): the banner shows it at the end of the section of the prompt
  (`UI.HELP_HIGHLIGHT`, `dark on white` and `<...>`), as a note of "current screen" only when the
  screen has no search: prompt; the screen adds only what is its own (which columns the
  filter looks in).

The screens move to it one at a time, when they are reviewed. Done: `screen_mempool`, the spend bundles views
(`_screen_spend_bundles_view`: patterns, all spend bundles, watch later), `screen_live_log` (the
results of its `search:`). Still to do: the other screens with a `search:` prompt.

## 20. No text outside a table

What a screen shows goes in a table: a state, a count, a date, a message, an error, the job that
runs and its result. No line of text drawn alone in the screen, in the empty space between
elements.

- a state is a table of properties, `property` and `value` (`SCREENS.tab_properties` in a tab):
  `coverage`, `full scan`, `live scan`; the job of rule 6 is a row `job`, its result a row
  `last action`; an error a row `error`; data not read yet a row with `loading...` as its value;
- a state of a few short values above the main element of a screen (a graph, a table) is a
  table of one row, a column per property, each as wide as its title or value
  (`SCREENS.state_row`): `blocks out of chain`, `forks`, `deepest fork` in `screen_reorgs`;
  when they do not fit, the widest get narrower and the table cuts them; `spread=True` gives
  the room left to all the columns (`screen_address_viewer`);
- an explanation (what the screen is, what a table means, how a number is made) is a note of the
  keys banner (`screenState.help_notes`, rule 3), never in the body;
- what is not text in this sense: the screen title (rule 1), the tab titles (rule 2), the
  buttons, a banner (rule 5), a graph and its labels;
- the output of a job (log lines) is a table too, one line a row.
- a table without rows is drawn empty, and says why in its first row, bold (`no fork in the node
  DB`, `no fork in this cell`; the live log while it reads or searches).
- the one exception: the message of a short job started by a button of a panel (rule 22) goes on
  the panel, white, beside the buttons, or on a row of the panel under them when it does not fit
  (what it does, then done or failed with the line that says why; the whole output in the debug
  log): `screen_name_the_unknown` (create pack).
- `screen_name_the_unknown` has two more lines of text, asked for by the user for this screen only:
  a line above the tabs, dark on white (`filter_match`), with no empty row under it, that says what
  is under the tabs (guesses from LLMs), and the steps to get guesses from an LLM, white on the panel of create pack.
  Both are left out in a terminal too low for them; the steps are always in the keys banner (`?`).

The screens move to it one at a time, when they are reviewed. Done: `screen_services`,
`screen_reorgs`, `screen_heatmap_selector` (the state of the scan, what the cell holds) and
`screen_address_viewer` (its balance, coins and hinted coins, puzzle hash and address). Still to
do: the screens with status lines under their title or between their elements.

## 21. A banner that asks a name has no button

A banner that asks a name (save or rename in a watchlist, watch later:
`ELEMENTS.create_save_address_banner`) opens with the cursor in the name field: `Enter` saves,
`Esc` closes it, there is no button. At the end of the field, inside its selection line (the `▀`
and `▌` go on around it, one shape with the field, rule 9), `<action> <what> >` white on green,
bold (`xch`), says what enter does (`save address >`, `rename address >`). A name refused (empty,
taken) is said inside the field (rule 4), and the cursor stays there. Its text is lowercase
(rule 8): `do you want to save the following address?`, `address name:`.

A banner with a second field (the notes of a watchlist entry, above the name) still opens in the
name field, so a plain save is still name and `Enter`. `Esc` in a field goes up to the fields
(`↑↓` chooses one, `Enter` goes into it), `Esc` there closes the banner. `Enter` in the other
field goes to the name field; only `Enter` in the name saves (all the fields).

Example: `w` in the address viewer and on a coin, `r` in the watchlist, watch later of a bundle.

## 22. Buttons of one subject: a group on a panel

The buttons of one subject (a setting and what acts on it: the keep policy of a DB, its time,
its delete now) are one group on a common background, like the panel of the filters (rule
12), but as wide as its content: `dark_green` from 2 columns before its buttons to 2 columns after
its widest row (not the whole width of the screen), as high as its rows of buttons (3 rows each),
the buttons drawn on it (`C_background`, and for `create_button` `C_button` `chia_green`,
`C_text` white, `C_selection` gray). Inside it they flow side by side (rule 7), the next row when
the window is too narrow; the panel grows with the rows and shrinks with the buttons shown. One
empty line between it and the block above (rule 7). The selection goes through them in 2d (rule
4). Draw the drop-downs last (`only_init`), so an open list goes over the panel. A button of
another subject stays out of the panel, even when it is near (the clear of the whole DB is not
the keep policy): on the screen background, one empty line under the panel.

Example: `_storage_policy_panel` (storage → spend bundles DB and Splash offers DB: `keep`,
`after`, `delete now` on the panel, `clear the whole DB` under it).

## 23. Every screen has a level

A screen is `ready` (reviewed against these rules), `preview` (not reviewed yet) or `dev` (a test
or a tool). A new screen starts as `preview`; it becomes `ready` when the user decides it after
its review. The level is in `SCREEN_LEVELS` at the end of `src/SCREENStiller.py`; a menu takes
the levels of its items (`MENU_ITEMS`).

## 15. Colors: only the palette, each color for its role

The interface uses only these colors, each for the role it has here. Every color of rototiller
is in `src/COLORStiller.py`, grouped by what it is for: the interface palette `COLORS.RGB` (each
color with its role), the graphs (`CANDLE_*`, `GRAPH_*`), the block band
(`BLOCK_FULLNESS_PALETTES`), the heat maps (`HEAT_*`) and the old UIgraph demo. No other module
writes a color value: a screen asks for a color by name (`screenState.colors`,
`screenState.colorPairs`, `COLORS.…`). A new color, or a
color in a new role, is a decision of the user: ask first.

| Role | Color (pair) |
| --- | --- |
| Screen background | `background` (0, 10, 45), the same as `tab_dark` |
| Text | `chia_green` on the background (`body`) |
| Table rows | `tab_soft` (light) and `tab_dark` (dark) alternating, green text |
| Selected row of the active table | dark on green (`tab_select`) |
| Title of a screen, selected tab, selected scale | white on green (`xch`) |
| Tab titles, labels on a table background | white on `tab_soft` (`title`) |
| Selection frame (rule 9) | `gray` (204, 205, 200: it reads as white) while selected, green while active |
| Banners, buttons in them | white on `tab_softer` (`copy_banner`) |
| The setup wizard | white on `background`; behind it the green intro at the first start, `tab_softer` from the services menu |
| Text field | green on `dark_green` (`text_field`); in a banner on `tab_even_softer` |
| Panel of a button (rule 12) | `dark_green` |
| Not available, not checked | `gray` text; `mid_gray` in a table whose rows also flash white (a mempool transaction under the node's minimum fee) |
| Error | `red` text (`error`), white on red (`error_white`) |
| The screens without a view: no node, a too small terminal | white on `red` (`nonode`) |
| Warning | `yellow_bee` text |
| Tags beside the title (rule 1) | a value white on `tab_softer`, a type white on `azure_up`, who holds it dark on `light_azure`, not known `gray` on `tab_soft` |
| A flag beside the title, in a box like it | dark on `yellow_bee` (`header`): `hinted` in the address viewer |
| Second warning, beside the first | `orange_ee`: the node syncing on the block band, a trade off the scale of its candle |
| Highlight for a moment | `white` text (a mempool transaction just validated) |
| Text a filter found, in a table | dark on `white` (`filter_match`, `TableLook.highlight`, rule 19) |
| What a table shows when it is not its usual content, the label above it | dark on `white` (`filter_match`, rule 2: the live log's `search results: …`) |
| What is under the tabs, a line above them (only name the unknown, rule 20) | dark on `white` (`filter_match`) |
| A warning about a table, the label above it | `red` on `white`, not bold (`error_label`, rule 2: the mempool's `the node is syncing, …`) |
| What enter does in a name banner | white on green, bold (`xch`, rule 21: `save address >`) |
| Rows a screen points out, in a table | dark on `white`, the whole row (`filter_match`, `TableLook.marked_rows`: the lines of a reorg in the live log) |
| Confirm button | `red`, cancel green, when it deletes (rule 5); `orange_ee`, cancel green, dark text, when it loses nothing (quit) |
| Action buttons (storage, services) | `chia_green` + white (start / resume / install / refresh / build / assemble), `yellow_bee` + dark text (restart / rescan / policy & timing dropdowns), `red` + white (stop / delete / clear / uninstall); disabled buttons stay muted gray |
| Graph bars | `azure_up` (up) and `white_down` (down) |
| Title of a sub menu | `mid_gray` (`menu_title`) |
| Hint of an empty text field (rule 9) | `mid_gray` on the field background |
| Lines between the coins of a bundle | creation `light_azure`, announcements `orange_btc`, on the background (`screen_transaction`, REMOVED ⇄ EPHEMERAL ⇄ ADDED) |

Data colors are not interface colors: a heat map, the block band, the delays of the node map, the VDF chains have their
own palette, used only there (in `COLORStiller` too).

The **colors** screen (main menu) shows them all: the palette with each role, the elements
(text, table, buttons, banner, text field, selection frame) and the data colors.

