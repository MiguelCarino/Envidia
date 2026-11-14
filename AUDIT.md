# Audit ledger

What a person has read in this repository, and what is still AI-written and
unread. Git cannot say: every commit is authored by Miguel whoever wrote the
code, so this file is the record.

**Default: every file not listed below is `ai`** — written by AI, not yet
read by a person.

| Status | Meaning |
|---|---|
| `ai` | Written by AI. No person has read it. |
| `reviewed` | A person read the whole file at the commit given. |
| `human` | A person wrote it. |

Only a person changes a Status. A `reviewed` file that changes after its
commit is reported as **stale** by
`Carino-Systems/baseline/check.py --provenance`: a review covers the code
that was read, not later edits.

Not listed and not code to study:

- third-party files: the self-hosted fonts under `web/fonts/` (SIL OFL) and
  `COPYING` (the AGPL text);
- `web/style.css` and `web/app.js` are adapted from ButterEye's `web/`; the
  parts taken over unchanged were reviewed there, if at all, not here.

| File | Status | By | Date | At commit | Notes |
|---|---|---|---|---|---|
