---
id: TASK-0222
title: >-
  What is cordis's authoring vocabulary for 0.2, and where do children,
  lifecycle events and later composition live?
status: In Progress
assignee:
  - '@bruk'
created_date: 2026-11-09 18:17
updated_date: '2026-12-25T03:30:00Z'
labels:
  - cordis
  - size-3
dependencies: []
references:
  - >-
    backlog/decisions/decision-0013 -
    Trim-cordiss-authoring-surface-to-four-steps-and-the-loader-handle-with-string-keys-provides-read-from-the-body-and-row-tables.md
type: design
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
The design question behind cordis's standalone launch, worked through docs-first against the code and the paper in conversation on 2026-11-09 and answered by decision-0013. The launch docs draft (the artifact the decision links) is the spec the renames are checked against.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Decision recorded (decision-0013) and accepted by the owner
- [ ] #2 The implementation tasks the decision lists exist on the board before any rename starts
<!-- AC:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Decision accepted by @bruk, 2026-11-09, in conversation: decision-0013 (status accepted). No code changed; the implementation is the eight tasks the decision lists, not yet filed. AC 2 is open until they are.

2026-12-24, @bruk: the paper port's surface (libs/cordis/DESIGN.md, arXiv:2608.25512) wins over decision-0013, now marked superseded. Do not file or implement its eight renaming tasks.
<!-- SECTION:NOTES:END -->
