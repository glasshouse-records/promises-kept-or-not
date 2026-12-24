# Handover, in plain words

**What this is.** A public record of what large fund managers write about voting and how their US funds
really voted. The data is on Zenodo, a search page on GitHub Pages, the program on GitHub.

**How it works.**
1. `scripts/routine.sh` saves the managers' policy pages every day. A page that changes is gone for
   good if nobody saved it, so this is the one thing that must keep running.
2. Votes are read from official SEC filings once a year (`scripts/annual.sh`, after mid-September).
3. `glasshouse engine build` sorts the votes into an index that answers questions.
4. `glasshouse release` writes the files for Zenodo. It refuses if a check fails.
5. `glasshouse story` helps an AI agent pick records. The program writes the text, a second agent
   attacks it, the firm is asked, and only your signature releases it. No story has been released.

**What to repeat.**

| When | What | Good result |
|---|---|---|
| daily (automatic) | `scripts/routine.sh` | "routine ok"; anything else is listed in words |
| every two weeks | connect a drive, `bash scripts/backup.sh /Volumes/<drive>` | ends with "ok"; the doctor warns if it is overdue |
| before each release | `QA_BEFORE_RELEASE.md` | every step passes |
| once a year, after mid-September | `scripts/annual.sh`, then with `--run` | each step says ok |
| twice a year | restore one backup into an empty folder (`docs/INCIDENT.md`, 6) | the checks pass |
| after any reported error | `docs/INCIDENT.md`, 4 | entry in `docs/CORRECTIONS.md`, new version |

**What expires or can change without notice.**
- Policy pages move: the daily check names a page that no longer opens.
- The Federal Reserve and EPA lists change their form: the check says "withdrawn by the source" or fails.
- Zenodo and GitHub logins: keep the recovery codes on paper. Losing GitHub means losing Zenodo.
- Program packages: `requirements/` holds fixed versions; `scripts/lock.sh` renews them once a year.
- The law: the EU duty to label AI-written texts (AI Act, Article 50(4)) applies since 2 August 2026.

**Before the first story.** You need a signing key with a password, its public half in
`/etc/glasshouse/release_signers` (owned by the system), a filled-in `config/publisher.yaml`, a mailbox
without your name, and someone with legal knowledge who reads the first text. See
`docs/RIGHT-OF-REPLY.md`.

**If something is wrong:** `docs/INCIDENT.md`. It starts with the step that limits the damage.
