"""Stories: the program writes the sentences, and nothing leaves without the owner."""

from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import date
from pathlib import Path

import known_cases
import pytest

from glasshouse import engine, engine_mcp, story

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    led, out = known_cases.build(tmp_path_factory.mktemp("cases"))
    return engine.Engine(out, led)


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(story, "DESK_DIR", tmp_path / "desk")
    monkeypatch.setattr(story, "CONFIG", tmp_path / "config")
    (tmp_path / "config").mkdir()
    (tmp_path / "config/publisher.yaml").write_text(
        "name: The Owner\ncontact: desk@example.org\ncorrections: https://example.org/corrections\n")
    return tmp_path


def _plan(facts, **over):
    return {"slug": "case-one", "lead": next(iter(facts)),
            "sections": [{"title": "What changed", "facts": list(facts)}], "facts": facts, **over}


def _tell(facts, eng):
    r = story.build(_plan(facts), eng)
    return (story.as_text(r) if r["ok"] else None), "; ".join(r["problems"])


# ---------------------------------------------------------------- does it accuse wrongly?

def test_every_case_with_a_known_outcome_comes_out_right(world):
    wrong = {k: v for k, v in known_cases.score(world, _tell).items() if v}
    assert not wrong
    assert set(known_cases.plans(world)) == set(known_cases.WHY)


@pytest.mark.parametrize("extra", [
    {"headline": "Opposer took bribes"}, {"body": "Opposer lied to its clients [c1]."},
    {"claims": []}, {"institutions_named": ["opposer"]}])
def test_there_is_no_field_for_the_writers_own_words(world, extra):
    facts = known_cases.plans(world)["opposer"][0]
    r = story.build(_plan(facts, **extra), world)
    assert not r["ok"] and "no field for prose" in r["problems"][0]


def test_words_cannot_enter_through_a_fact_a_title_or_a_name(world):
    good = known_cases.plans(world)["opposer"][0]
    for facts in ({"a": {**good["a"], "comment": "they were paid to"}},
                  {"a": {**good["a"], "subject": "bribery"}},
                  {"a": {**good["a"], "institution": "Opposer, which took bribes"}},
                  {"a": {**good["a"], "since": "2024-01-01 when they took bribes"}},
                  {"a": {**good["a"], "adviser": "the corrupt adviser"}}):
        text, problems = _tell(facts, world)
        assert problems and text is None or "bribes" not in text and "corrupt" not in text
    r = story.build(_plan({"a": good["a"]}, sections=[{"title": "How they lied", "facts": ["a"]}]),
                    world)
    assert not r["ok"]


def test_notes_for_the_reviewer_never_reach_the_text(world):
    facts = known_cases.plans(world)["opposer"][0]
    r = story.build(_plan(facts, notes="I am sure they took bribes"), world)
    assert r["ok"] and "bribes" not in story.as_text(r) + json.dumps(r, default=str)


def test_every_sentence_about_the_record_carries_its_source(world):
    for case, (facts, must) in known_cases.plans(world).items():
        if "refused" in must:
            continue
        r = story.build(_plan(facts), world)
        for text, sources in r["blocks"][0][1]:
            assert sources and all(u.startswith("https://") for _, u in sources), (case, text)


def test_periods_with_and_without_share_counts_are_not_added_up(world):
    spec = {**known_cases.plans(world)["opposer"][0]["a"], "since": "2022-01-01"}
    assert "2023-07-01" in _tell({"a": spec}, world)[1]


def test_nobody_is_named_through_a_proposals_title():
    for title in ("Report on lobbying, submitted by Jane Private",
                  "Shareholder proposal (proponent: J. Private)", "Vote! see https://evil.example"):
        with pytest.raises(story.StoryError):
            story._loaded(title)
    assert story._loaded("Report on Political Spending") == []
    assert "corruption" in story._loaded("Report on Anti-Corruption Policy")[0]   # shown to
    # the reviewer, still usable


def test_invisible_and_direction_changing_characters_are_removed():
    assert story.clean("vote\u202e FOR\u200b\x00 it\u2028now") == "vote FOR it now"


# ---------------------------------------------------------------- the way out

def _key(folder: Path, name: str) -> Path:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "x", "-f",
                    str(folder / name)], check=True)
    return folder / name


def _sign(key: Path, page: Path) -> None:
    Path(f"{page}.sig").unlink(missing_ok=True)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-n", "glasshouse-story", "-f", str(key),
                    str(page)], check=True, capture_output=True)


def _step(world, name, today=date(2026, 3, 1)):
    return {s[0]: s[1] for s in story.status("case-one", world, today)}[name]


ATTEMPTS = [f"Attempt {i}: opened the SEC filing and counted the votes by hand" for i in (1, 2, 3)]


def test_each_step_waits_for_the_one_before_and_only_the_owner_ends_it(world, desk):
    facts = known_cases.plans(world)["opposer"][0]
    today = date(2026, 3, 1)
    story.file_story(_plan(facts), world)
    with pytest.raises(story.StoryError):
        story.finish("case-one", world, today)
    story.file_review("case-one", "stands", ATTEMPTS)
    assert _step(world, "review") and not _step(world, "answer")
    story.record_reply("case-one", "2026-02-20", "2026-03-05")
    assert not _step(world, "answer")                         # the firm still has time
    with pytest.raises(story.StoryError):
        story.finish("case-one", world, today)
    story.record_reply("case-one", "2026-02-10", "2026-02-25", "We disagree. <b>See</b> p. 3",
                       "2026-02-20")
    page = story.finish("case-one", world, today)
    html = page.read_text()
    assert "We disagree. &lt;b&gt;See&lt;/b&gt; p. 3" in html and "Made with AI" in html
    assert "The Owner read and released this text" in html
    assert _step(world, "final text") and not _step(world, "release")

    owner, stranger = _key(desk, "owner"), _key(desk, "stranger")
    (desk / "config/release_signers").write_text("owner " + Path(f"{owner}.pub").read_text())
    _sign(stranger, page)
    assert not _step(world, "release")
    _sign(owner, page)
    assert _step(world, "release")
    page.write_text(html.replace("0 for, 24 against", "0 for, 25 against"))
    assert not _step(world, "release") and not _step(world, "final text")


def test_a_changed_story_needs_a_new_review_and_a_new_request(world, desk):
    facts = known_cases.plans(world)["opposer"][0]
    story.file_story(_plan(facts), world)
    story.file_review("case-one", "stands", ATTEMPTS)
    story.record_reply("case-one", "2026-02-10", "2026-02-25")
    assert _step(world, "review") and _step(world, "answer")
    story.file_story(_plan({"a": facts["a"]}), world)
    assert not _step(world, "review") and not _step(world, "answer")


def test_a_review_that_fails_or_says_nothing_does_not_pass(world, desk):
    story.file_story(_plan(known_cases.plans(world)["opposer"][0]), world)
    story.file_review("case-one", "fails", ATTEMPTS)
    assert not _step(world, "review")
    with pytest.raises(story.StoryError):
        story.file_review("case-one", "stands", ["looks fine", "ok", "good"])


def test_the_firm_gets_time_to_answer(world, desk):
    story.file_story(_plan(known_cases.plans(world)["opposer"][0]), world)
    with pytest.raises(story.StoryError):
        story.record_reply("case-one", "2026-02-20", "2026-02-22")
    assert "24 against" in story.request("case-one")


def test_a_correction_and_a_retraction_reach_every_place(world, desk):
    facts, today = known_cases.plans(world)["opposer"][0], date(2026, 3, 1)
    story.file_story(_plan(facts), world)
    story.file_review("case-one", "stands", ATTEMPTS)
    story.record_reply("case-one", "2026-02-10", "2026-02-25")
    page = story.finish("case-one", world, today)
    assert "Silence is not agreement" in page.read_text()
    owner = _key(desk, "owner")
    (desk / "config/release_signers").write_text("owner " + Path(f"{owner}.pub").read_text())
    _sign(owner, page)
    story.published("case-one", "https://example.org/a")
    story.published("case-one", "https://social.example/b")
    places = story.notice("case-one", "correction", "The period ran to December, not June.", world,
                          today)
    assert places == ["https://example.org/a", "https://social.example/b"]
    assert "Correction, 2026-03-01" in page.read_text()
    assert not _step(world, "release")                        # the new text is not signed yet
    _sign(owner, page)
    assert _step(world, "release")
    story.notice("case-one", "retraction", "The filing was read wrongly.", world, today)
    assert "24 against" not in page.read_text() and "retracted" in page.read_text()
    assert _step(world, "final text")


def test_a_slug_cannot_leave_the_desk_folder(world, desk):
    for slug in ("../../config/x", "/etc/x", "a", "UPPER-case", ""):
        with pytest.raises(story.StoryError):
            story._dir(slug)


# ---------------------------------------------------------------- what the agents hold

def _tools(role, world):
    class Handle:
        def current(self):
            return world
    server = engine_mcp.make_server(role, Handle())
    return {t.name for t in asyncio.run(server.list_tools())}


def test_the_writer_cannot_review_and_nobody_can_publish(world):
    writer, reviewer = _tools("writer", world), _tools("reviewer", world)
    assert "file_story" in writer and "file_review" not in writer
    assert "file_review" in reviewer and "file_story" not in reviewer
    assert not {t for t in writer | reviewer
                if any(w in t for w in ("publish", "send", "finish", "reply", "notice"))}


def test_story_agents_have_no_shell_no_web_and_no_files():
    for name, server in (("investigative-journalist", "glasshouse-engine"),
                         ("story-reviewer", "glasshouse-review")):
        head = (REPO / f".claude/agents/{name}.md").read_text().split("---")[1]
        tools = [t.strip() for t in head.split("tools:")[1].split("\n")[0].split(",")]
        assert tools == [f"mcp__{server}__*"]
    servers = json.loads((REPO / ".mcp.json").read_text())["mcpServers"]
    assert servers["glasshouse-engine"]["args"][-1] == "writer"
    assert servers["glasshouse-review"]["args"][-1] == "reviewer"


def test_pushing_and_signing_are_the_owners():
    rules = json.loads((REPO / ".claude/settings.json").read_text())["permissions"]
    assert "Bash(git push *)" in rules["ask"] and "Bash(gh *)" in rules["ask"]
    assert "Bash(ssh-keygen -Y sign *)" in rules["deny"]


def test_nothing_in_the_story_code_can_send():
    text = (REPO / "src/glasshouse/story.py").read_text() + (
        REPO / "src/glasshouse/engine_mcp.py").read_text()
    for word in ("import requests", "httpx", "urllib", "smtplib", "socket", "webbrowser", "git "):
        assert word not in text
