"""Stories: the program writes the sentences, and nothing leaves without the owner."""

from __future__ import annotations

import asyncio
import json
import sqlite3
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


TODAY, FILED = date(2026, 3, 1), "2026-02-01"


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(story, "DESK_DIR", tmp_path / "desk")
    monkeypatch.setattr(story, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(story, "SIGNERS", tmp_path / "signers")
    monkeypatch.setattr(story, "_system_owned", lambda p: True)       # tested on its own below
    (tmp_path / "config").mkdir()
    (tmp_path / "config/publisher.yaml").write_text(
        "name: The Owner\ncontact: desk@example.org\ncorrections: https://example.org/corrections\n")
    return tmp_path


def _plan(facts, **over):
    return {"slug": "case-one", "facts": facts, **over}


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
    {"claims": []}, {"lead": "x"}, {"sections": [{"title": "How they lied"}]}])
def test_there_is_no_field_for_the_writers_own_words(world, extra):
    r = story.build(_plan(known_cases.plans(world)["opposer"][0], **extra), world)
    assert not r["ok"] and "no field for prose" in r["problems"][0]


def test_nothing_the_writer_typed_is_ever_printed(world):
    """Put a marker into every value of every working plan: refused, or not in the text."""
    for facts, _ in known_cases.plans(world).values():
        for i, spec in enumerate(facts):
            for key in [*spec, "comment"]:
                for value in ("ZEBRA took bribes in 2019", ["ZEBRA"], {"ZEBRA": 1}, None, 1e400,
                              10**30, True, "ZEBRA\ud800", f"{spec.get(key)} ZEBRA"):
                    changed = [dict(f) for f in facts]
                    changed[i][key] = value
                    r = story.build(_plan(changed, notes="ZEBRA"), world)
                    text = story.as_text(r) if r["ok"] else ""
                    assert "ZEBRA" not in text, (key, value)
                    assert not (r["ok"] and key == "comment")
    for bad in (None, 5, [], {"slug": "case-one", "facts": 5}, {"slug": "case-one", "facts": [["a"]]},
                {"slug": ["x"], "facts": []}, {"slug": "../x", "facts": []}):
        assert not story.build(bad, world)["ok"]


def test_look_alike_letters_do_not_make_a_sentence_disappear(world):
    spec = dict(known_cases.plans(world)["returned"][0][0], words="\u0430sk for \u0430 climate transition plan")
    assert "not in that version" in _tell([spec], world)[1]


def test_text_that_others_wrote_is_listed_for_the_owner(world):
    r = story.build(_plan(known_cases.plans(world)["speaker"][0]), world)
    assert r["quoted"] and all(q in story.as_text(r) for q in r["quoted"])


def test_every_sentence_about_the_record_carries_its_source(world):
    for case, (facts, must) in known_cases.plans(world).items():
        if "refused" in must:
            continue
        r = story.build(_plan(facts), world)
        for text, sources in r["blocks"][0][1]:
            assert sources and all(u.startswith("https://") for _, u in sources), (case, text)


def test_one_firm_one_adviser_and_the_house_is_not_blamed_for_one_adviser(world):
    r = story.build(_plan([{"type": "record", "institution": "mixedhouse", "adviser": "SOUTH",
                            "subject": "climate"}]), world)
    assert "funds voted by SOUTH" in r["headline"]
    assert "other advisers (NORTH)" in story.as_text(r)
    two = [known_cases.plans(world)[c][0][0] for c in ("opposer", "crowd")]
    assert "one manager" in _tell(two, world)[1]


def test_a_policy_never_stands_beside_votes_it_did_not_govern(world):
    policy = {"type": "policy", "commitment_id": known_cases._version(world, "opposer", 0),
              "words": known_cases.FIND}
    assert "broken promise" in _tell([known_cases.plans(world)["opposer"][0][0], policy], world)[1]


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


def _step(world, name, today=TODAY):
    return {s[0]: s[1] for s in story.status("case-one", world, today)}[name]


ATTEMPTS = [f"Attempt {i}: opened the SEC filing and counted the votes by hand" for i in (1, 2, 3)]


def _file(world, case="opposer"):
    r = story.file_story(_plan(known_cases.plans(world)[case][0]), world)
    assert r["ok"], r["problems"]
    path = story._dir("case-one") / "data-as-of.json"
    story._save(path, {**story._load(path), "filed": FILED})
    return r["text_sha256"]


def _ask(asked="2026-02-10", deadline="2026-02-25", **k):
    return story.record_reply("case-one", asked, deadline, today=TODAY, **k)


def _finish(world, case="opposer"):
    story.file_review("case-one", _file(world, case), "stands", ATTEMPTS)
    _ask()
    return story.finish("case-one", world, TODAY)


def _owner(desk):
    key = _key(desk, "owner")
    story.SIGNERS.write_text("owner " + Path(f"{key}.pub").read_text())
    return key


def test_each_step_waits_for_the_one_before_and_only_the_owner_ends_it(world, desk):
    sha = _file(world)
    with pytest.raises(story.StoryError):
        story.finish("case-one", world, TODAY)
    story.file_review("case-one", sha, "stands", ATTEMPTS)
    assert _step(world, "review") and not _step(world, "answer")
    _ask("2026-02-20", "2026-03-05")
    assert not _step(world, "answer")                         # the firm still has time
    with pytest.raises(story.StoryError):
        story.finish("case-one", world, TODAY)
    _ask(answer="We disagree. <b>See</b> p. 3", answered="2026-02-20")
    _ask()                                                    # noting the request again ...
    page = story.finish("case-one", world, TODAY)
    text = page.read_text()
    assert "We disagree. &lt;b&gt;See&lt;/b&gt; p. 3" in text and "no answer" not in text  # keeps it
    assert "Made with AI" in text and "The Owner read and released this text" in text
    assert _step(world, "final text") and not _step(world, "release")
    owner, stranger = _owner(desk), _key(desk, "stranger")
    _sign(stranger, page)
    assert not _step(world, "release")
    _sign(owner, page)
    assert _step(world, "release")
    page.write_text(text.replace("0 for, 24 against", "0 for, 25 against"))
    assert not _step(world, "release") and not _step(world, "final text")


def test_the_list_of_who_may_release_belongs_to_the_system(tmp_path):
    mine = tmp_path / "signers"
    mine.write_text("owner ssh-ed25519 AAAA")
    assert not story._system_owned(mine)
    assert str(story.SIGNERS).startswith("/etc/")


def test_a_review_counts_only_for_the_text_the_reviewer_read(world, desk):
    read = _file(world, "onebadmonth")
    now = _file(world, "opposer")
    with pytest.raises(story.StoryError, match="read it again"):
        story.file_review("case-one", read, "stands", ATTEMPTS)
    story.file_review("case-one", now, "stands", ATTEMPTS)
    story.file_review("case-one", now, "fails", ATTEMPTS)
    assert not _step(world, "review")                         # one failure is enough
    for few in (["looks fine", "ok", "good"], [ATTEMPTS[0]] * 3):
        with pytest.raises(story.StoryError):
            story.file_review("case-one", now, "stands", few)


def test_a_changed_story_needs_a_new_review_and_a_new_request(world, desk):
    story.file_review("case-one", _file(world), "stands", ATTEMPTS)
    _ask()
    assert _step(world, "review") and _step(world, "answer")
    _file(world, "onebadmonth")
    assert not _step(world, "review") and not _step(world, "answer")


@pytest.mark.parametrize("dates", [
    {"asked": "2026-02-20", "deadline": "2026-02-22"}, {"asked": "2001-01-01"},
    {"asked": "2099-01-01", "deadline": "2099-02-01"},
    {"answer": "No.", "answered": "1999-01-01"}, {"answer": "No.", "answered": "2026-03-20"},
    {"answer": "No."}, {"answered": "2026-02-20"}])
def test_the_request_and_the_answer_have_real_dates(world, desk, dates):
    _file(world)
    with pytest.raises((story.StoryError, ValueError)):
        _ask(**dates)
    assert "24 against" in story.request("case-one")


def test_a_finished_story_cannot_be_exchanged(world, desk):
    page = _finish(world)
    before = page.read_text()
    with pytest.raises(story.StoryError, match="finished"):
        story.file_story(_plan(known_cases.plans(world)["speaker"][0]), world)
    story._save(story._dir("case-one") / "plan.json", _plan(known_cases.plans(world)["speaker"][0]))
    with pytest.raises(story.StoryError):
        story.notice("case-one", "correction", "The period ran to May, not to June.", world, TODAY)
    assert page.read_text() == before and not _step(world, "facts")


def test_a_correction_and_a_retraction_reach_every_place(world, desk):
    page = _finish(world)
    assert "Silence is not agreement" in page.read_text()
    owner = _owner(desk)
    _sign(owner, page)
    story.published("case-one", "https://example.org/a")
    story.published("case-one", "https://social.example/b")
    places = story.notice("case-one", "correction", "The period ran to December, not June.", world,
                          TODAY)
    assert places == ["https://example.org/a", "https://social.example/b"]
    assert "Correction, 2026-03-01" in page.read_text()
    assert "before its correction" in page.read_text()
    assert not _step(world, "release")                        # the new text is not signed yet
    _sign(owner, page)
    assert _step(world, "release")
    story.notice("case-one", "retraction", "The filing was read wrongly.", world, TODAY)
    assert "24 against" not in page.read_text() and "retracted" in page.read_text()
    assert _step(world, "final text")


def test_a_slug_cannot_leave_the_desk_folder(world, desk):
    (desk / "desk").mkdir()
    (desk / "desk/linked-one").symlink_to(desk)
    for slug in ("../../config/x", "/etc/x", "a", "UPPER-case", "", None, "linked-one"):
        with pytest.raises(story.StoryError):
            story._dir(slug)


def test_one_question_cannot_take_the_machine(world, monkeypatch):
    monkeypatch.setattr(engine, "SQL_SECONDS", 0.2)
    for query in ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT MAX(i) FROM n",
                  "SELECT zeroblob(900000000)"):
        with pytest.raises((ValueError, sqlite3.Error)):
            world.sql(query)
    assert len(world.sql("SELECT * FROM proposals", limit=-1)["result"]) == 1
    assert world.sql("SELECT 1 AS one")["result"] == [{"one": 1}]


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
    assert "Bash(*ssh-keygen*)" in rules["deny"]


def test_nothing_in_the_story_code_can_send():
    text = (REPO / "src/glasshouse/story.py").read_text() + (
        REPO / "src/glasshouse/engine_mcp.py").read_text()
    for word in ("import requests", "httpx", "urllib", "smtplib", "socket", "webbrowser", "git "):
        assert word not in text
