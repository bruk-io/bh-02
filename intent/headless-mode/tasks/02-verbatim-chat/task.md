---
kind: task
step: 2
delivers: [R3]
size: 2
---
# Task: Let the chat send every line to the model

## What to build

Step 2 of `intent/headless-mode/plan.md`; the spec's R3. A headless task may be text piped in, so it
must never run as a command (`!` runs a shell command as the person).

In `bh-02/plugins/chat-cordis-plugin/`:

- `src/chat_cordis_plugin/chat.py`: `converse` takes a setting that sends every line to the loop.
  When it is on, `commands.claims` is never asked, so a line starting `/` or `!` goes to the loop as
  written. What commands already hold for the model (`take_for_model`) is handled as before.
- `src/chat_cordis_plugin/wiring.py`: the `chat:converse` component takes a config with
  `verbatim: bool = False` (the component ignores its config today) and passes it to
  `chat.converse`.

The shipped composition leaves it false, so the app behaves as before. The `bh-02 run` task of this
intent sets it through an override of the `chat` row.

## Done when

- With `verbatim` on, `test_chat.py` shows `!touch x` and `/clear` reaching the loop as written, with `commands.claims` and `commands.run` not called.
- With `verbatim` off, a claimed line still goes to the command and not to the loop.
- `test_chat_wiring.py` shows the row's config `verbatim = true` taking effect, and the default being false.
- `scripts/check` passes.
