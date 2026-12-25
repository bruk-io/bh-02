---
kind: intent
author: Bruk Habtu
---
# Intent: Run a task with nobody at the keyboard, with an explicit approval policy

## Problem

bh-02 is a TUI today and needs a way to run a task with nobody at the keyboard (headless), which is useful beyond an eval. (From DRAFT-0013 in `archive/backlog/drafts/`, which was drafted from a conversation with the owner and not yet corrected by him.)

The recommendation the owner answered "yes" to was: build headless mode first as its own intent, with an explicit approval policy. On benchmarks against Claude Code he said to wait.

## Proposed outcome

- bh-02 runs a task with nobody at the keyboard: started with the task, it works until the model answers, then exits with what happened.
- A headless run has an explicit approval policy: which calls may run without a person is stated, not left to what happens when a question has nobody to answer it.
- Any policy that lets calls run unasked, beyond what the approval rule already lets run, is one the person chose explicitly for the run.

## Affected users and systems

- The owner, and anyone else who runs bh-02 with nobody at the keyboard.
- bh-02 itself, which is a TUI today.
- The jail and the approval rule.
- The models row and which credential a run uses.

## Constraints

- The jail and approval rule hold in a headless run.
- The credential rule in CLAUDE.md holds in a headless run.
- No benchmark is built or run under this intent: benchmarks against Claude Code wait.

## Open questions

Nobody has answered these. Each recommendation is Claude's, not the owner's.

### Q1: What happens to a call that would need approval when the person allowed nothing?

Recommendation: it is refused. Anything that would need approval is refused unless the person's own flag for the run allows it. The model is told it was declined, the run goes on, and what was refused is reported at the end. This matches what the approval rule's documentation already says: with nobody to ask, the answer is no.

### Q2: What can the person's flag allow, and how finely?

Recommendation: one flag, off by default, that allows everything the TUI would have asked about: inputs and extension loads under `--no-jail`, tools that run in bh-02's own process, and a sub-agent's start past the session budget. Per-tool or per-kind allowances wait for a use. Only the command line turns it on, never a file the model can write.

### Q3: How is the task given, and what does "what happened" look like?

Recommendation: the task is an argument or standard input. The model's final answer goes to standard output and everything else (notices, refusals, errors) to standard error. A machine-readable form waits for a use.

### Q4: What does the exit status say?

Recommendation: zero when the model answered, non-zero when it could not (no usable model or credential, a runner that refuses to start, a model error). A refused call alone does not make the run fail, but it is reported.

### Q5: Is a headless run a session like any other?

Recommendation: yes. It is saved, listed by `bh-02 sessions`, can be resumed, and can be read by `bh-02 trajectory` and `scripts/model-friction`.

### Q6: What does a headless run do on a Mac, where the confined runner refuses to start?

Recommendation: the same as the TUI. Without `--no-jail` it fails and says why. With `--no-jail` and no allowing flag, every input is refused, so a useful run needs both flags, each chosen by the person.

### Q7: When is a run over if the model has answered while something it started is still running, and is a run bounded?

Recommendation: the run waits for the sub-agents it started, then ends what else it started, as closing the app does. No new time or step limit in the first version; the wider question of bounding long-running work is DRAFT-0006.
