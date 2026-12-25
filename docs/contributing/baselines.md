# Baselines from real sessions

What three scripts measured on 2026-12-25 over one person's local bh-02 sessions, so that a later
change has something to compare with. Totals only.

**The sample is small and uneven.** There were 23 sessions, but only 11 ran a python input, 6 ran
ten or more, and the three busiest hold three quarters of the inputs. Read the figures as a
record, not as how models behave in general.

## Output cost (`scripts/output-cost --json --examples 0`)

It reads every transcript of a session, the ones `/clear` and `/compact` kept and sub-agents'
included.

| figure | value |
|---|---:|
| python inputs that ran | 302 (4 more never ran) |
| characters of their output | 1,162,615 |
| characters of every tool's results | 1,164,731 |
| output per input: median | 1,368 |
| output per input: 90th percentile | 12,380 |
| output per input: 99th percentile | 20,109 |
| output per input: largest | 20,111 |
| largest tenth (31 inputs), share of all results | 51.7% |
| inputs cut at the cap | 27 (8.9%) |
| characters the cuts left out | 340,924 |
| cleanable: ANSI codes | 1,614 characters in 1 input |
| cleanable: carriage-return redraws | 0 |
| cleanable: runs of identical lines | 837 characters in 61 inputs |
| cleanable in all | 0.2% of python output |

### The output cap

The cap stays at 20,000 characters, and these figures do not support choosing another. All 27
cuts come from 3 sessions, and 21 of them from one. What a lower cap would cut is decided by those
few sessions, and the sizes stop at the cap, so they do not show how long the cut outputs wanted
to be beyond the total left out. Measure again once cuts come from many more sessions.

Cleaning outputs before they are counted against the cap would have saved little here (0.2%).

## Model friction (`scripts/model-friction`, the table only)

It reads each session's live transcript only, so it counts fewer inputs than the output cost
does: 23 sessions, 81 replies, 279 inputs. Its `cut_output` is counted its own way, so it need not
match the cuts above.

| signal | count | per 100 inputs | sessions |
|---|---:|---:|---:|
| no_such_tool | 0 | 0.0 | 0 |
| no_code | 0 | 0.0 | 0 |
| nudged | 0 | 0.0 | 0 |
| shell_shaped | 36 | 12.9 | 2 |
| shell_for_files | 4 | 1.4 | 2 |
| error | 9 | 3.2 | 3 |
| forgotten_name | 2 | 0.7 | 2 |
| uncaptured_output | 0 | 0.0 | 0 |
| timeout | 0 | 0.0 | 0 |
| cut_output | 28 | 10.0 | 3 |
| repl_restarted | 0 | 0.0 | 0 |
| reuse_miss | 1 | 0.4 | 1 |
| declined | 2 | 0.7 | 2 |
| interrupted | 2 | 0.7 | 2 |
| claude_code | 6 | 2.2 | 3 |
| extension_written | 0 | 0.0 | 0 |
| instructions_changed | 1 | 0.4 | 1 |
| startup_file | 6 | 2.2 | 2 |

What each signal means is in the script.

## Cache efficiency (`scripts/cache-efficiency --json --examples 0`, summed)

Summed over every session and sub-agent, all models together, with the default lifetime (3600
seconds where a step records none) and threshold (0.9). A session has figures only where its
steps record usage.

| figure | value |
|---|---:|
| sessions with at least one step counted | 6 |
| sub-agent transcripts | 2 |
| steps counted | 351 |
| steps left out (no usage, or partial) | 53 |
| input tokens | 21,505,615 |
| cache read tokens | 20,453,435 |
| cache written tokens | 559,383 |
| output tokens | 293,046 |
| hit rate (cache read over input) | 95.1% |
| write share (cache written over input) | 2.6% |
| breaks: expiry | 2 |
| breaks: inside the lifetime, no cause found | 5 |
