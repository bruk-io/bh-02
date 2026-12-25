# tui-cordis-plugin

bh-02's ui: a Textual app bound as `input`, `output` (whose `confirm` asks about the model's code in a
modal) and `frame` by `tui:ui`, and small rows that push into the app's frame: the status
bar's fields (`tui:status`: the session's id and the model; `tui:grades`: the jail's grades)
and the palette's commands (`tui:palette`). The screen is the conversation (the chat view over the composer),
the whole width, a line naming the everyday keys under the composer, and the status bar along the bottom. Imports nothing from any other plugin;
the shapes are in `../../CONTRACTS.md`.

- **Value half** (no cordis): `app.py` (the `BhApp` and `running`, which runs it on the event loop
  cordis already runs), `ports.py` (`TuiInput`, `TuiOutput` and `Frame`, the values the ui binds as `input`,
  `output` and `frame`, and the `Bridge` they share with the app), `messages.py` (what they post), `render.py` (events as text or theme-styled
  `Content`, pure: markdown-ish prose, highlighted code, coloured diffs), `history.py` (the
  session's history file, and `replayable`, the pure choice of what to draw again),
  `frame.py` (the usage and model fields and the palette's entries, pure), `status.py` (what
  the frame's rows need, `ModelField` and `GradesField`), `theme.py` (the themes the app registers),
  `bh01_theme.py` (every colour: generated, never edited), `tokens.py` (bh-01's token CSS to
  that module's source, pure), `widgets/` (one module per widget: `ChatView`, `Composer`,
  `StatusBar`, `ApprovalScreen`, and the palette's `CommandsProvider`).
- **`wiring.py`**: the rows. `tui:ui` depends on its config alone, so no reload elsewhere
  restarts the app and loses the chat view.

## With nobody at the keyboard

`bh-02 run` puts `tui:headless` where the `ui` row is, and `tui:headless_agents` in a row of its
own. They are here, not in the app, because this package may already touch the terminal and owns
the session's history file, so a resumed session draws the headless conversation.

- **`tui:headless`** binds `input`, `output` and `frame` with no app. Its config is the `task`,
  `allow` (a function: whether every question is answered yes) and `history`. `allow` must be
  callable, which no TOML value is, so no layer or `--patch` file turns the allowance on, even one
  naming this component in a row of its own.
- **`input.read()`** gives the task once, after `loader.settle()`: sent at once, an extension's
  tools are not yet registered and are missing from the whole run. Read again, the reply is over: it
  waits for the sub-agents, lists what was refused, and returns None if the reply ended `answered`,
  else raises a recoverable failure, which is the command's exit status.
- **`output`** writes the text of the step that answered to standard output, and everything else
  to standard error. `confirm()` is the one place a headless run's policy is: it returns what
  `allow` says and keeps what it refused. The askers and the `approval` rule do not change.
  **With `bh-02 --no-jail run --allow-all` it answers yes to everything, so the model's code runs
  with the person's permissions and nothing asked.** The list of what was refused is written when
  the run ends, however it ends short of the process being killed.
- **`frame`** shows nothing; it holds the `roster` that `tui:headless_agents` hands it. That is a
  row apart because the agents row depends on `output`, so the headless row can't depend on
  `roster`.

**The app owns the terminal.** A child process that inherits fd 2 paints over it, so every
child's stderr goes to a file (the Python process's and brig's do) or is captured (`!COMMAND`'s,
the commands plugin's), `--trace` takes a file, and anything the shell must say waits until the
app has exited. The gate's `terminal-io` and `print-input` keep every other module off the
terminal.

The input, output and frame never touch a widget: cordis's coroutines run outside the app's task, so they post a
message and the app draws it. Whatever ends the app (Ctrl-Q, `/exit`, `/quit`, a crash) ends
the bridge: a pending `read()` returns None (a crash: raises `AppCrashed`, which reaches the
command line through the chat row's `done`), replies waiting on Ctrl-C return, `closed()` returns
(the chat row cancels a command still running, so a `!` command doesn't keep bh-02 alive),
questions are a no. Ctrl-C is a priority binding that interrupts the running reply and never
quits; one pressed after a line is sent and before its reply listens (or during a command: a
slash command, a `!` one) is held for the reply, and the next read drops it. Held and still
unheard a moment later, it was pressed during a command, which it doesn't stop, and the app
says so, and that leaving does. Esc stops a running reply exactly as Ctrl-C does
(`stop_reply`, a binding that is not priority, so it is the last to want the key: the list of
commands closes on it, a question is declined by it and the palette closed by it, and only
that); with no reply running, a command included, it does nothing and says nothing. `confirm()` comes from
plain coroutines (not Textual workers), so the modal is `push_screen` with a callback resolving a future. Questions are
shown one at a time, the rest queued; an interrupted reply cancels its future and its modal
comes down wherever it is (anything shown over it is popped first); Ctrl-C with a question up
answers every open one no and interrupts the reply. No palette opens over a question. A
question just shown answers nothing for 0.4 s (`GRACE`; `BhApp(grace=...)`), its keys line
dimmed meanwhile: a person typing when it comes up ("Run n...") must not decline it with the
`n`. Those keys are dropped, not handed to the composer: the modal holds focus, and a message
half-typed around a question is less surprising cut short than finished with stray letters.
Ctrl-C still stops the reply at once. A sub-agent's question (one carrying `agent`, its
name and type) says who asks above it: `Agent general-1 (general) asks:`.

The frame. `tui:palette` pushes the `commands` broker's `specs` method itself, which the
palette (Ctrl-P) calls each time it opens, so a command registered
after the push is offered with no reload; choosing one sends `/name` through the input as if
typed, or puts `/name ` in the composer when it takes arguments; a spec's `choices` (read each
time it opens too) are entries of their own that run at once (`/model claude/haiku`, one per model).
`/help` and `/exit` are the ui's own entries. Typing a one-line `/` in the composer
shows the same entries as a list between the chat view and the composer (decision-0003): read
once when it opens (a command registered meanwhile shows at the next opening), filtered per key,
prefix matches then substring matches, at most 8 rows. Up/Down move the highlight, Tab completes
without running, Enter takes the highlight only when it was moved or the text is a strict prefix
of its call (otherwise the text is sent as typed), Esc closes it for the line, Ctrl-J and
Shift+Enter close it. It never takes focus and closes on a question or when the composer loses
focus. Control characters are stripped from every entry (`frame.palette_entries`) for both views.

**History.** Up on the composer's first line (a long line counts as the rows it is drawn in)
recalls the line sent before, Down on its last line goes forward, and past the newest Down gives
back the draft that was being typed (`recall`, pure: a frozen `Recall` of the lines sent and where
the person is in them, and steps that return the next one or None, when the key is the text area's
as before). It is in memory for the run: every line sent joins it (a message, a `/command`, a `!`
line, and a command run from the list or the palette, as sent), none is ever changed (an edited
recalled line sent is one more line), and sending ends the walk. A recalled line has the cursor at
its end. Layers: the slash list's Up and Down come first, so with it open they move its
highlight; a recalled line keeps the list shut until it is edited (or the list would take the
next Up from the history), and a question up holds the keys itself. `tui:status` shows the running session's id (from
the `session` value, `(resumed)` after it on a resume), and asks
the `models` value which model the model row names now and on which provider (`models.current()`;
`config.model_row`, `model`, names the row whose lifecycle it follows): `claude/sonnet (claude-code)`
(narrow: `claude/sonnet`). It listens to the `lifecycle` events to show it again at each of that row's events:
`claude/sonnet (claude-code, starting…)` (narrow: `claude/sonnet…`) from the row's unloading (or `reload`) until it is active again, so a
`/model` or `/clear` shows the new model at once and that it is still starting (the Claude
CLI takes seconds); its first push reads the row's state from the loader's `status()`. It
depends on the loader, `lifecycle`, `models`, `session`, `frame` and its config, none of which `/clear` or
`/model` replaces, so it never reloads with them. `tui:grades` is the jail field (`GradesField`),
a row of its own over the `runner`, the `approval` rule, `frame` and `output`: the grades of the
runner's last start (before any, the runner's own), `jailed` or `unjailed` as the rule's
`confined` says (`render.jail_forms`). The runner tells it each start (`on_start`), so it follows
a Python process started again in place, never showing a start gone by, and none of it reloads
with `/clear`; what a start says the person should know (`started.notice()`: on Linux, the paths
its jail holds with a mount the host can undo) is shown once as a note in the conversation
(`output.show`), each time it reads differently from the last told. Each field's row reloads
only with what it shows, so the frame keeps nothing across a reload: a field removed is gone at
once, and a row that comes back pushes it again. Two rows pushing one field: the later push
shows until it is removed. A row pushes over what does not restart (the status row over `models`
and `session`, the grades row over `runner`, told each start), so `/clear` blanks none of them. The
output's lifecycle tells the bridge which rows are coming up, so a line typed while nobody
reads says `⧗ waiting for loop to start; ...` and is read once it is up. It names only rows that
bind a key, which is all the chat row depends on: a status-bar row reloading with them is not
waited on. A sub-agent's rows (`agents/NAME/...`, its own conversation's) are neither noted nor
waited on: the output passes over their lifecycle, which `--trace` keeps. A restarted row's old fiber ends `inactive` before its new one's `reload`; a line kept
in that moment says it waits at the `reload`. The chat row reads
again only once a restart a command queued is done (`jobs`), so a line typed right after
`/model` or `/clear` stays in the bridge for the new chat row; the command's `restarting` event
names the rows, which such a line says it waits for. The bridge holds nothing back itself. The `usage` field is the output's own: the session's running totals of usage
events (each event is one step's usage, so they sum), starting from what the session's history
already holds, so a resumed session's field counts its earlier runs too. `/clear` resets none of
it: `cleared` starts a new conversation, not a new session, and what the session spent stays
spent. Once a step has ended with its usage still `partial` (stopped before the provider counted
its output), the output and cost totals are lower bounds and end in `+`.

`running` puts the loop's task factory back once the app is up (Textual makes it eager at
start, and the event loop is cordis's too). The theme is registered in `App.__init__` and every
custom `$bh-*` token has a default in `get_theme_variable_defaults` (a test checks), since a
real launch parses every stylesheet at startup and `run_test()` does not.

**Streaming.** The output posts a reply's events in batches, never faster than the app draws
them (`Shown` carries a future the app settles once drawn; the next batch gathers meanwhile,
and reading waits once it is large), and yields to the event loop after every event, so a reply
that yields everything at once still leaves Ctrl-C heard mid-reply. The app joins each run of
streamed text before drawing and recording it.

**The keys line.** One line under the composer names the everyday keys (`widgets/keys.py`, `render.keys_line`,
pure): `Enter send  Ctrl-J new line  Esc stop  PgUp/PgDn scroll  ↑/↓ history  Ctrl-T copy reply  Ctrl-P
palette  Ctrl-Q quit`, 116 cells, then the same with the keys and words short (`↵ send  ^J newline ...`, 86) and
with one-space gaps (79, which is what fits an 80-column terminal beside the line's left margin), then fewer of
them as the width falls, copy first and then history, scroll, new line, send, palette and stop, never quit. The
widest that fits is shown, again whenever the width changes. The keys are the ones the code binds, and a
test presses every key the line names (read from the line itself) and sees it do what it says; the docs'
Keys table (`docs/bh-02/using/commands.md`) is checked to list the same ones. Ctrl-O is still bound to nothing.

**Working.** While a reply runs or a command does (`!`, `/compact`), a line between the chat view and the composer
says so and for how long: `Working · 12s`, then `Working · 1m 05s`, then `Working · 1h 02m` (`render.working_line`,
pure). The `Working` widget redraws it from a Textual timer (`set_interval`, every `WORKING_EVERY`, one second),
never a loop or a wait: the timer starts with the first of what is running and stops when the last of it ends, and
the next one counts from its own start. A reply is what is streaming: from `ReplyStarted` to `ReplyEnded`, which the
output posts whether the reply finished, was stopped with Ctrl-C or Esc, or failed. A command is a line being
handled, which the bridge knows and the stream does not (a command is shown only once it answers, and its own notes
are streams that start and end: `/compact` says it is asking the model, then runs for as long as the summary takes):
a line is handled from the moment it is handed out to the chat row until the chat row reads again (`Bridge.handling`),
or, for a command whose answer restarts rows (`/clear`, `/model NAME`, `/compact`: the chat row reads again only
once they are up), until that answer is shown. The bridge posts `Handling` at every change, and the app times the
line while a reply streams or a line is being handled, so a command's answer ends it. The app is told by message,
never by asking the bridge afterwards, so a line read right after a reply (one typed meanwhile and kept) is a new
one: the count starts again from zero. The first tick comes a second in and the line is hidden until then, so a
command that answers sooner (most do) never flashes it or moves the chat view. The line is the same for both: it
says only that something runs and for how long. Esc, Ctrl-C and the note a held Ctrl-C leaves are the bridge's and
`stop_reply`'s as before and know nothing of it. `BhApp(clock=, working_every=)` are the seams a test drives.

**Paging.** PageUp and PageDown in the composer scroll the chat view a page (`Composer.Paged`, which
the app answers with `ChatView.page`) and leave the focus and the cursor where they are, with the
slash list open too (they are not its keys); with a question up they are the modal's. A chat view
follows new output while it is at its end; a page up releases it and reaching the end anchors it
again, as the mouse wheel does (both are Textual's `scroll_to`). `page` guards the two cases
`scroll_to` gets wrong: with nothing to scroll, or a page down from the end, it would release the
anchor with no movement to restore it, and the output that came next would not be followed.

**Focus after the mouse.** A click or a drag in the chat view focuses the ChatView (Textual focuses what is
clicked), and the keys typed next would go nowhere. The screen posts `TextSelected` at every mouse up, wherever the
pointer is let go, and the app answers it by giving the focus back to the composer when the ChatView has it
(`BhApp._return_focus`). It is given back on mouse up, and the chat view is not stopped from taking it from the mouse,
because Tab can put it there too and a click in it then would still leave the keys going nowhere (the composer also
loses the focus for the length of the click, as it did, so the list of commands is closed by it). The selection stays
shown (the screen holds it, not the focus) until the person types: Textual clears a screen selection when the
composer's cursor moves. Tab still takes the focus to the chat view and back, and PageUp and PageDown scroll it from
the composer. Only the ChatView itself is given back: a clipped line or a thinking title the person clicked keeps the
focus (a control they chose, TASK-0089.07), and a question's modal keeps its own. A scrollbar dragged while the
chat view has the focus from Tab gives it back too, since the mouse up does not say where it was.

**Copying** goes to the terminal's clipboard through Textual's `copy_to_clipboard` (an OSC 52
escape sequence, so it reaches the local clipboard over SSH where the terminal allows it, and a
terminal that ignores it copies nothing: a test sees only what the app asked to copy, `app.clipboard`,
and the line it showed). `BhApp` overrides `copy_to_clipboard` to say how much in one line, so every
way of copying says it alike, Textual's own included. The line is a toast, not a line of the
conversation: one there would split a reply that is still streaming (the chat view draws the
person's own lines only once the reply ends, for the same reason). Four ways: **Ctrl-C** with text
selected that has not been copied yet copies it, clears the selection and stops nothing (the
composer's own selection when it has the focus, else the chat view's, which Textual keeps), and
otherwise stops the reply as before, so a second Ctrl-C after a copy stops it. A selection counts as
copied once any copy of it was made (`BhApp.copy_to_clipboard` remembers it, with where it is and
what it reads, so a different selection or new text under the same range is new): a mouse
selection is copied as it ends and stays shown, and the Ctrl-C that follows must stop the reply, not
copy the same text again. What copy on select leaves uncopied is a selection of one character, one
made without a mouse up (Textual's select all), and the composer's own; Ctrl-C copies those. Never
while a question is up (Ctrl-C then answers it no).
**Cmd-C** is Textual's own `super+c`, bound by the screen's copy and by the text area's: the priority
Ctrl-C binding never shadowed it, and it reaches the app only where the terminal passes Cmd to
programs (the kitty keyboard protocol). A **mouse selection** in the chat view is copied when the
mouse lets go (the screen's `TextSelected`, posted at every mouse up, a click included); a click, or
one character, copies nothing and says nothing, and the selection stays shown. **Ctrl-T** copies the
newest reply whole (`ChatView.reply`, `render.newest_reply`): the text blocks after the last
message, as the model wrote them (the markdown source, not what is drawn), a blank line between,
so a reply that stops for tool calls and goes on comes whole; when the newest message has no text
yet it is the one before; with none, it says `Nothing to copy: no reply yet`. It is a free key:
the text area binds no `ctrl+t`, nor does a screen or the app, and no terminal keeps it, while
Ctrl-O (Claude Code's), Ctrl-R, Ctrl-G and Ctrl-N are keys readline and Claude Code give other
meanings. Esc never copies (it also clears a selection: Textual's own, the screen's escape key, which the
app's non-priority Esc binding leaves to run; a test presses it with the focus in the chat view and
in the composer, a reply running or not).

**The bell.** When the line in hand is done (`Handling`: a reply finished, a command answered)
and the terminal last said it lost the focus (Textual's `AppBlur`, `app_focus`), the app rings
the terminal's bell. It follows the handled line, not each reply's end, so notes rows show on
their own (a background agent's) don't ring, and lines typed ahead ring once, after the last.

**Tables** (`render.markdown`) are lines starting with `|` with a dash row second, drawn a line
for a line with columns as wide as their widest cell. `render.settle_point` keeps a streaming
table in one piece, up to four times a piece's size; past that it is cut and the later rows show
as written. There is no reflow: a table wider than the chat view wraps.

**The chat view** draws a reply as it streams: a block per event, a CSS class per kind. Text
and thinking grow one `Stream`, which settles its text into pieces of a couple of dozen lines
and re-draws only the open one, so a chunk costs the same at line 2,000 as at line 1 (a Pilot
test times it). Text with no newlines settles by size: a piece longer than 2,000 characters is
cut at its last line end or space, which ends a line there on screen (a paragraph that long is
drawn as two), so a long paragraph costs the same at its end as at its start too. Thinking folds to one line once the reply moves on. A result or a call hangs
beside its marker and an input's code has a left border, so wrapped lines keep their gutter.

**Clipped blocks open.** A tool result is cut at 12 lines, a diff or the code a call carries at 40, and
`▶ 8 more lines` stands under what shows (`render.Clip`, pure: the lines, how they are drawn, how many
show; `Clipped`, the widget). A click on that line, or Enter or Space once it has the focus (Tab and
Shift+Tab reach it: Shift+Tab from the composer is the newest), shows every line (`▼ 8 more lines`),
and the same closes it, as a finished thinking block opens. Closed is how every new block starts,
and what was opened is not kept in the history. The rest is drawn at the first opening, not before:
code is highlighted whole and cut, so a string that began above the cut is still one below it, and
a block nobody opens costs what its first lines do (a result is at most 20,000 characters
from the Python tool; 2,000 lines took about 0.1 s to draw on opening and 10,000 about 1 s, on
the event loop, once, when the person asked). Opening only changes the block's height. It does not use
Textual's `Collapsible`, which scrolls itself into view when it toggles, and a scroll releases the
chat view's anchor: a chat view following its end (its layout pins it to the new end) goes on
following, and one scrolled away stays where it is. Reaching a line by keyboard is different and
deliberate: Shift+Tab onto a line that is off screen scrolls the chat view to it (Textual scrolls to
what takes the focus, a scroll like any other), so the chat view stops following new output until
it is back at its end, as TASK-0089.04 has it for PageUp; a test follows that through (Shift+Tab,
Enter, PageDown to the end, then new output is followed again). The label is not selectable, so it is
not copied. A click leaves the focus on the label, as it does on a thinking block's title.

**History.** With `history` in its config (a session's layer sets `{"history":
"<session>/events.jsonl"}`), the app appends every entry the chat view draws to that file
(JSON lines: the events, streamed runs joined, and the ui's own `user`, `reply_end` and
`noted`), and the row draws
its last `replay` entries (400; a streamed run counts as one) again when it starts. Once the
file holds more than twice `replay` entries it is trimmed as the row starts (a temporary file,
then a rename) to a `carried` entry (how many were trimmed, and the usage they added up to)
and the last `replay`, so it never grows without bound; a trim that fails leaves the file
whole, removes its temporary file and says so in the chat view. `/clear` reaches the ui as a
`cleared` event: the chat view drops every block and the note that follows is all it shows,
with any line typed after `/clear` that is still waiting to be read (it is drawn again);
the file records `cleared` like any event, and a replay starts after the last one (`/compact`'s
too, so a resume shows the conversation from the note carrying the summary), while the
usage before it still counts (the session's totals). The file is the ui's own; the row still
depends on its config alone.

**The look is bh-01's.** `scripts/sync-tokens` copies bh-01's `dist/tokens/colors.css` and
`dist/themes/default.css` into `bh-01-tokens/` (a snapshot, so the tests need no bh-01
checkout) and writes `bh01_theme.py` from it: `bh-01-dark` (the default) and `bh-01-light`,
Textual's fields mapped from bh-01's roles (`tokens.THEME_FIELDS`), and every
`--bh-color-<role>` as `$bh-<role>` (`$bh-text-muted`, `$bh-border`, `$bh-primary-glow`, ...;
`rgba()` becomes `#RRGGBBAA`). `scripts/sync-tokens --check` fails when either is stale
(`scripts/check` runs it when bh-01 is checked out beside this repository, and says it skipped
otherwise), and a test fails when the committed module is not what the snapshot generates. A widget's CSS names
roles, never colours; mandarin (`$bh-primary`, `$bh-ring`) is for what can be acted on or is
selected. Every stylesheet is parsed against each theme in a test, as a real launch does.

The status bar shows its fields in a fixed order (session, model, jail, usage,
then any other). Each field is pushed with its shorter forms (`frame.status(field, text,
*shorter)`: the status row's short form of the session id, `frame.usage_forms`, the grades row's `render.jail_forms`), so the bar
never parses text back. When they don't fit it gives up room a step at a time: narrower
separators, the session as its id's last part (`↻` marks a resumed one: `b1c2 ↻`; `--resume`
takes it), usage in short (`12k/678 $0.12`), the jail's axes by their initials (`jailed w✓ n✓
r✓ e✓`, then `w✓n✓r✓e✓`), its grades as glyphs alone (`jailed ✓✓✓✓`, in the order fs_write,
network, fs_read, env). Once the line fits, each field gets back the fullest form that still
fits, the session's first, so a step a later one made needless is undone. Only when the
shortest forms don't fit is the widest field cut at a word's end with `…`, then fields dropped
(any other, session, model, usage). The jail's field is never cut or dropped. Muted text in the frame (the bar, the usage chip,
the modal's keys) is `$bh-text 70%`, not bh-01's `text-muted`, which
measures about 2.2 to 2.6:1 on these surfaces; 70% is 5.2:1 or better in both themes. The
approval modal's background is translucent, so the conversation shows through around it; its
code is highlighted as the chat view's is (`render.code`, in theme tokens).
