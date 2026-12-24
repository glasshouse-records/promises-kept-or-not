# When something goes wrong

Short playbooks for the incidents a solo-maintained public dataset can actually
have. Each one starts with the step that limits damage, because that step is the
one people skip when they are stressed. Record every incident afterwards (what
happened, when, what was done) in a private note. If it touched the published
data, also record it in [`CORRECTIONS.md`](CORRECTIONS.md).

## 1. A secret was exposed (token, key, password)

The project needs no secrets to build or test, so this mainly means a GitHub
or Zenodo token.

1. **Revoke it first**, at the service that issued it (GitHub → Settings →
   Developer settings; Zenodo → Applications). Deleting the file or commit does
   **not** help: assume anything pushed was copied within minutes.
2. Check the service's security log for use you don't recognise.
3. Only then clean it out of the repository history if needed. Revoking makes
   the leaked value worthless, so cleaning up is housekeeping.

GitHub push protection is on and blocks most known token formats before they
land. It is a safety net, not a guarantee.

## 2. An account is taken over (GitHub or Zenodo)

1. Use the account recovery codes (kept offline) to get back in. GitHub support
   **cannot** restore an account that has 2FA on and no recovery codes. Zenodo
   sign-in goes through GitHub, so losing GitHub means losing Zenodo too.
2. Change the password, remove unknown SSH keys, tokens, OAuth apps and
   sessions, and turn 2FA on again.
3. Check the repository for commits, branches, releases, workflow changes or
   settings changes you didn't make (Settings → Audit log for the org). Check
   that branch protection on `main` is still on.
4. Check Zenodo for new versions or edited metadata. A version published by an
   attacker cannot be deleted by us: publish a corrected version and record it
   under section 4 below.

## 3. Malicious or broken code reached `main`

1. Revert the commit on `main` (a new commit, not a force-push).
2. If CI or a release ran from it, treat every artifact built after it as
   suspect: compare release files against their `MANIFEST.sha256` and the
   commit recorded in `DATASHEET.md`.
3. If a dependency was the cause, pin the last good version in
   `requirements/ci.txt` (run `scripts/lock.sh`) and record it in `SECURITY.md`.

## 4. Wrong data was published

Published Zenodo files are permanent. That is intended: a public record that can
be quietly edited cannot be trusted. Errors are **corrected**, never erased.

1. Confirm the error against the primary source (the SEC filing, the archived
   policy document). Don't correct on someone's say-so alone.
2. Fix the cause in code with a regression test, rebuild, and verify.
3. Record it in `CORRECTIONS.md`: what was wrong, which releases carry it, how
   big it is, which release fixes it.
4. Publish a corrected Zenodo version and say in its notes what it corrects.

## 5. A legal letter, takedown demand, or data-protection request

Examples: a cease-and-desist, a defamation claim, a copyright notice, or a
person asking for their name to be removed or corrected.

1. **Don't reply on substance, and don't delete anything, before reading it
   with someone qualified.** Hasty deletion can look like an admission. Hasty
   argument can make things worse. Acknowledging receipt is fine.
2. Keep everything: the letter, how it arrived, the date, and the exact record
   it concerns (its source URL and retrieval date).
3. Check the record against its primary source. A record copied accurately
   from a public filing, with its source cited, is the strongest position there
   is. A genuine error goes through section 4.
4. Decide with advice. This decision belongs to the maintainer and is never
   automated.

## 6. Local data was destroyed (by a person, a script or an agent)

The ledger (`data/glasshouse.db`) can be rebuilt from public sources, which
takes time. The captured policy archive (`data/commitments/`) **cannot** be
rebuilt: a policy page that has since changed is gone for good.

1. Stop whatever was running. Don't run any ingest or cleanup "to fix it".
2. Restore from the newest copy made by `scripts/backup.sh`, in `data/backups/`
   or (better) the off-machine `glasshouse-backup/` folder. First check it with
   `shasum -a 256 -c SHA256SUMS-<date>`, then unpack the policy archive into
   `data/`, likewise the newest `private-and-stories-<date>-<time>.tgz` (answers of firms, stories,
   signatures; one called `INCOMPLETE-` lacks something), and load the `.sql.gz` into a fresh ledger. Re-ingest the big tables
   from their public sources.
3. Run `glasshouse integrity` and `glasshouse doctor` before doing anything else.

Agents working on this repository are denied the commands that delete these
stores (`.claude/settings.json`). That only stops accidents. The real
protection is a regular copy kept off this computer.

## 7. If the maintainer is unavailable

- The published data stays available permanently on Zenodo under its DOI.
  Nothing needs to be maintained for it to stay citable.
- The code repository stays public. If maintenance stops for good, the right
  ending is to archive the repository (read-only), not delete it.
- Anyone can rebuild the dataset from public sources with the code and
  `docs/PUBLISHING.md`, except for the captured policy documents. Releases
  publish each version's metadata and SHA-256 hashes, but not the documents
  themselves, so only the maintainer's archive and its copies hold them. Those
  copies are what a successor needs. The published hashes let anyone check
  that a recovered document is the one that was cited.
