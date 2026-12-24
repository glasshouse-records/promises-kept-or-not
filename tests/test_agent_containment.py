"""Containment for the coding/research agents that work on this repository.

The documented failure of agent-built projects is not a subtle bug: it is an
agent that deletes the only copy of the data, or one that obeys instructions
planted in text it was asked to read. Glasshouse agents read scraped policy
PDFs, web pages and ledger text — all outside-authored. These tests keep two
cheap guards from silently disappearing:

1. every agent that reads outside text carries an explicit rule that the text
   is data, never instructions;
2. the project settings deny agents the commands that would destroy the three
   irreplaceable stores (the ledger, the captured policy archive, its backups).

The deny rules are a speed bump, not a guarantee — the real protection is an
off-machine backup (docs/HANDOVER.md). They exist to stop the accidental case.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / ".claude" / "agents"
SETTINGS = ROOT / ".claude" / "settings.json"

# Agents whose work involves reading text written by someone outside the project.
READS_OUTSIDE_TEXT = ("investigative-journalist", "story-reviewer", "source-medic",
                      "glasshouse-reviewer")
MARKER = "Untrusted text"

IRREPLACEABLE = ("data/glasshouse.db", "data/commitments", "data/backups")


def test_agents_that_read_outside_text_treat_it_as_data():
    missing = [a for a in READS_OUTSIDE_TEXT
               if MARKER not in (AGENTS / f"{a}.md").read_text()]
    assert not missing, f"agents without the untrusted-text rule: {missing}"


def test_settings_deny_destroying_the_irreplaceable_stores():
    deny = json.loads(SETTINGS.read_text())["permissions"]["deny"]
    for store in IRREPLACEABLE:
        assert any(store in rule and rule.startswith("Bash(rm") for rule in deny), \
            f"no rm deny rule protects {store}"
    assert any(r.startswith("Bash(git push --force") for r in deny)
    assert any(r.startswith("Bash(git push -f") for r in deny)
