# Archive

`backlog/` is the Backlog.md board this repository used before asdlc. It is history: nothing here
is updated. Open work moves to an intent when someone picks it up.

decision-0013 is superseded by the paper port of cordis (`libs/cordis/DESIGN.md`), merged in
pull request #41.

## Closed since

Obsolete or superseded, closed 2026-12-25.

- TASK-0205: the leak sweep was in `libs/brig`'s tests, which left this repository with `libs/brig` (TASK-0176).
- TASK-0214: the test was `libs/brig`'s, which left this repository (TASK-0176); it is bruk-io/brig's to run.
- TASK-0217: the shared session jail went in the port to brig v0.1.0 (TASK-0176): each program has its own jail.
- TASK-0220: the refused-mount mark and degraded jails went with the port to brig v0.1.0 (TASK-0176).
- TASK-0221: all three findings were in the shared session jail, which the port to brig v0.1.0 removed (TASK-0176).
- TASK-0222: the paper port of cordis (`libs/cordis/DESIGN.md`, pull request #41) superseded its answer, decision-0013.
- TASK-0079.15: brig's checks went to bruk-io/brig with the library; bh-02's jail on a Mac is TASK-0196.
- DRAFT-0001: the repository no longer uses Backlog.md (asdlc replaced it), so the workaround it reports is not needed.
- DRAFT-0009: the failing test was `libs/brig`'s, which left this repository (TASK-0176).
- DRAFT-0012: done by TASK-0176: bh-02 runs on bruk-io/brig and `libs/brig` is gone; the Mac jail is TASK-0196.

## Open when it was archived

| id | status | title (from the file name) |
|---|---|---|
| TASK-0035 | To Do | On darwin a jailed program that leaves its process group still ends with the jail |
| TASK-0070 | To Do | Recall the auto memories a message needs told with the persons message |
| TASK-0079 | In Progress | brig jails any sandbox technology many processes in one jail every grade still honest |
| TASK-0079.15 | Closed | Run brigs and bh 02s darwin only checks on a Mac |
| TASK-0080.10 | To Do | Open a tmux pane per sub agent after darwins check that Seatbelt stops a connection to the tmux socket |
| TASK-0084 | In Progress | brig keeps processes in one jail apart and takes a container as a jail |
| TASK-0086 | In Progress | Sub agents after the first run what TASK 0080s run deferred |
| TASK-0089 | To Do | Make bh 02s TUI comfortable for everyday use with small quality of life changes |
| TASK-0092 | To Do | Make bh 02s plugin contracts and composition easier to trust and learn as the family grows |
| TASK-0171 | In Progress | A claude code endpoint can run on an Anthropic API key not only a subscription token |
| TASK-0172 | In Progress | An api key claude code endpoint can name its base_url |
| TASK-0173 | To Do | Models reuse what they keep in the python REPL |
| TASK-0173.01 | In Progress | Count reuse misses in scripts model friction |
| TASK-0173.02 | In Progress | Tell the model the REPLs live variables after compact |
| TASK-0173.03 | To Do | Make reuse plain in the python section |
| TASK-0173.04 | In Progress | Tell the model what each input bound rebound or deleted |
| TASK-0174 | In Progress | Measure prompt cache efficiency across sessions |
| TASK-0175 | To Do | What the python tool prints to the model is shaped and bounded |
| TASK-0175.01 | To Do | Measure what the python tools outputs cost |
| TASK-0175.02 | In Progress | Cap the repr of an inputs last expression |
| TASK-0175.03 | To Do | Clean an inputs output before it counts against the cap |
| TASK-0175.04 | To Do | Keep an inputs stderr apart from its stdout |
| TASK-0175.05 | To Do | Lower the output cap and say what a cut cost |
| TASK-0196 | To Do | bruk io brig a Seatbelt jail for darwin |
| TASK-0203 | To Do | A fiber whose task is cancelled before it starts leaves its parents retire waiting for ever |
| TASK-0204 | To Do | test_bootings 2 s deadlines fail when boots are slow 28 workers |
| TASK-0205 | Closed | brigs leak sweep fails the last test of every worker on darwin no usr bin docker |
| TASK-0208 | To Do | Full suite only setup ERRORs in host paths warden and cordis tests on darwin |
| TASK-0211 | To Do | Make test_a_linux_jail_ends_when_the_host_replaces_or_removes_a_secret_it_holds hold under the parallel run |
| TASK-0213 | To Do | Lift pypeekers tree sitter cap so the workspace can use 0.26 |
| TASK-0214 | Closed | Run the root confinement test in CI |
| TASK-0216 | To Do | Find why scripts check on darwin fails with a killpg EPERM and an appender teardown error |
| TASK-0217 | Closed | Let darwin share one session jail by narrowing each starts channel and scratch grants |
| TASK-0218 | To Do | Make test_a_linux_jail_ends_when_the_host_renames_over_a_write_deny_and_a_new_one_holds_it hold a write in the tripwires window fails its later assertion |
| TASK-0219 | To Do | Close the jail's hole to the kernel's session keyring: a jailed program reads a host secret (high priority, security; tracked as bruk-io/brig TASK-0062) |
| TASK-0220 | Closed | Keep the jail fields refused mount mark while any degraded jail runs |
| TASK-0221 | Closed | Fix three low findings in the shared session jail |
| TASK-0222 | Closed | What is cordiss authoring vocabulary for 0.2 and where do children lifecycle events and later composition live |

## Drafts

- DRAFT-0001 (closed): Report Backlog.mds project_name quote stripping upstream
- DRAFT-0002: Tidy auto memory in the background as Claude Codes auto dream does
- DRAFT-0003: Find out how Claude Codes extract memories pass saves memories without the main agent
- DRAFT-0005: Decide whether the memory tool refuses a memory over Claude Codes recall cap
- DRAFT-0006: Decide how long running work is bounded and what the parent model and the person are told of running agents
- DRAFT-0007: Run the REPL under the projects own .venv
- DRAFT-0009 (closed): brig test_a_launch_scoped_helper_that_never_exits fails on a stale jail dir record missing namespaces
- DRAFT-0012 (closed): Run bh 02s jail on the new brig library and remove libs brig
- DRAFT-0013: See how bh 02 does on a harness benchmark beside Claude Code on the same model
- DRAFT-0014: Say each fact about bh 02 once so the prose stops drifting
- DRAFT-0018: pyproject lists src paths for three plugins that are not in the repo
- DRAFT-0019: bh 02 worker agent still names local.env as the Claude credential
