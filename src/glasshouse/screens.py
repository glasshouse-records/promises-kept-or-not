"""Screens over the evidence engine .

A screen turns the engine's proposal-level index into ranked LEADS. Nothing here is a
finding: every candidate goes to the investigative-journalist, the story-reviewer and the owner.
Read-only: the engine is opened read-only and nothing is written.

Rules from the rubric, enforced here:
  * under 30 ballots -> dropped, not down-ranked;
  * rates are engine (proposal-level) rates only, never mixed with the line-level layer;
  * advisers are never pooled (an entity is `institution` or `institution/ADVISER`);
  * 2022-23 legacy rows (weight_basis 'lines') are counted and flagged: every candidate
    gives its counts and rate with and without them, and `holds_without_legacy`.

S3 peer outlier. Ballots are `ballot_key`s voted FOR/AGAINST by >= 3 entities (the engine's
`peers` definition). For entity E in theme T and year Y: `entity_rate` is E's FOR-rate on
those ballots; each other entity P gets a rate over the ballots E and P both voted (only if
that overlap is >= 30 ballots); `peer_median` is the median of those rates and `n_peers`
their number (>= 2 required). `gap_pp` = (entity_rate - peer_median) * 100. Candidate when
|gap_pp| >= 15 and n_ballots >= 30. score = |gap_pp| * sqrt(n_ballots): size matters as
much as distance (rubric item 2).

S5 ESG-labelled funds. A fund series whose name matches ESG_NAME is compared with the
SAME entity's (institution + adviser) other, non-ESG-named series on the SAME
environmental/social shareholder proposals (roll-back proposals excluded as the engine
does). A series' position on a proposal is FOR or AGAINST only if all its decided lines
agree. `entity_rate` = the ESG series' FOR-rate over the shared proposals; `peer_median` =
mean over proposals of the FOR share among the other series. Both directions are reported:
`differs` (gap >= +15 pp), `with_house` (gap <= +5 pp, i.e. within 5 pp or below),
`between`. Each theme (ES_THEMES) is scored on its own, the 30-ballot floor applies per
row, and the `pooled` row (all themes) is a summary only. An ESG adviser group (adviser
key ending _SUSTAINABILITY/_SOCIAL/_ESG/_SUSTAINABLE, or every series ESG-named) is
compared, kind `group`, with the same institution's non-ESG group sharing the most items.
An item filed under several proposal ids (same company, meeting, wording) counts once.

S2 say vs do. For each institution (or institution/ADVISER) and theme, the engine's
`say_vs_do` supplies the policy versions, the sentences matching the theme and each
version's in-force window; nothing here re-matches policy text except one filter: a said
sentence counts as a stated stance only if it mentions the theme (contradictions.THEMES) and
reads "generally ... support / vote for / vote in favor" with no hedge (STANCE_HEDGE). Votes in
the window are the theme's decided ballots (share classes collapsed, MIXED left out). Hit:
a stance, >= 30 decided ballots, support rate <= S2_MAX_RATE AND >= 20 pp below the median
of the other firms' FOR-rates on the SAME ballots (ballots >= 3 firms voted; per-peer rate over
the shared ballots, peers with >= 30 of them, >= 2 peers; catch-alls excluded, share classes
collapsed): `peer_median`, `n_peers`, `n_shared`, `gap_pp`; score = -gap_pp * sqrt(n_shared).
When the stance sentence is about disclosure/reports, the rate, floor and peer control use
disclosure/report proposals only (`proposal_type`, a keyword rule); the full-theme rate and
the type mix stay as context. Ambiguous-polarity ballots are left out of the rate and
counted per candidate (`n_ambiguous_ballots`) so it reconciles with `ask say_vs_do`, which
includes them. Windows over GAP_DAYS (no capture for over a year) are never used. An institution
whose advisers differ is only ever paired adviser by adviser; a version without an
adviser there is unpaired and skipped.

Chance. Looking at hundreds of managers, themes and years, some stand out by luck. Every
candidate carries `chance`: how many candidates at least this strong the screen would show if
nobody differed from their peers (the tail probability of the gap for that many ballots, times
`n_tested`, the comparisons the screen made; capped at 1). Above CHANCE_LIMIT the printout says
"may be chance". It treats ballots as independent; they are not, so luck does better than this.

S1 walk-back. For consecutive readable versions A -> B of one document (one adviser),
`policy_diff` gives the removed sentences. A removed sentence mentioning theme T
(contradictions.THEMES commitment words) is a removal unless an added sentence is a near
copy (difflib ratio >= S1_REFLOW: a reflow, not a removal). Support on T is measured on
ballots >= 3 firms voted (S3's peer ballots) in the window before B's capture date
(from max(A's capture, 365 days earlier)) and after it (until the next version or 365 days):
`entity_rate` = FOR-rate; each other firm with >= 10 of those ballots on each side gets its
own before/after FOR-rate on the same ballots, and `peer_change_pp` is the MEDIAN of their
changes over `n_peers` firms (>= 2 required). Hit: both sides >= 30 ballots, the entity fell
>= 10 pp and by >= 10 pp more than its peers' median change. The change date is only known to lie between two captures.
"""

from __future__ import annotations

import ast
import difflib
import json
import math
import re
import statistics
import subprocess
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from . import engine
from .contradictions import THEMES as POLICY_THEMES
from .http import DATA_DIR
from .ledger import NON_LEGACY_VOTE_SQL, iso_meeting_date

MIN_BALLOTS = 30
MIN_MANAGERS = 3
MIN_OVERLAP = 30
MIN_PEERS = 2
GAP_PP = 15.0
S5_TOLERANCE = 0.05
S5_DIFFERS_PP = 15.0
ES_THEMES = ("climate", "nature", "human-rights", "labor-rights", "board-diversity")

MIN_MATCH_RATE = 0.5
CHANCE_LIMIT = 0.05

# Adviser keys that are catch-all buckets, not a manager: never a peer, never a comparison
# group, never an entity. (engine.UNLABELLED, engine.EXTERNAL, and the config key UNRESOLVED.)
CATCH_ALL = engine.CATCH_ALL

# Proposal wordings whose direction is uncertain (does FOR mean more or less of the theme?):
# direction uncertain, check sponsor. Excluded from S3/S5 rates by default and counted;
# `include_ambiguous=True` / `--include-ambiguous` keeps them.
AMBIGUOUS_POLARITY = re.compile(
    r"congruen|misalign|third-party"
    r"|retirement plan.*climate|climate.*retirement plan"
    r"|net[\s-]zero.*risk|risk.*net[\s-]zero"
    r"|climate commitments.*impact|impact.*climate commitments", re.IGNORECASE)

ESG_GROUP_KEY = re.compile(r"_(?:SUSTAINABILITY|SOCIAL|ESG|SUSTAINABLE)$", re.IGNORECASE)

# Whole words, except the stems Sustainab* and Responsib* (Sustainable, Sustainability,
# Responsible, Responsibly). "Impactful Growth", "Greenwich", "Socialite", "Cleanse" and
# "Parisian" do not match: precision over recall.
ESG_NAME = re.compile(
    r"\b(?:ESG|Sustainab\w*|Climate|Clean|Green|Responsib\w*|Impact|Social|Paris"
    r"|Low[\s-]Carbon|Fossil[\s-]Fuel[\s-]Free)\b", re.IGNORECASE)


def esg_name(name: str | None) -> bool:
    return bool(name and ESG_NAME.search(name))


def _split_entity(ent: str) -> tuple[str, str | None]:
    inst, _, adv = ent.partition("/")
    return inst, adv or None


def is_catch_all(ent: str) -> bool:
    """`institution/UNRESOLVED`, `/EXTERNAL`, `/unlabelled`: a bucket, not a manager."""
    return _split_entity(ent)[1] in CATCH_ALL


def _firm_keys(eng: engine.Engine) -> dict[str, set]:
    """institution -> the real (non catch-all) adviser keys its registrants can resolve to."""
    out: dict[str, set] = defaultdict(set)
    for r in eng.db.execute("SELECT institution_id, adviser, rules FROM registrants"):
        keys = {r["adviser"]} - {None}
        if r["rules"]:
            keys |= engine.rule_keys(json.loads(r["rules"]))
        out[r["institution_id"]] |= keys - CATCH_ALL
    return out


def firm_of(ent: str, firm_keys: dict[str, set]) -> str:
    """The firm behind an entity, so one adviser filed under two institutions (Harris
    Associates as `harris_oakmark` and `natixis/HARRIS_ASSOCIATES`) is one firm. An entity
    `inst/KEY` is firm KEY; a bare `inst` is firm KEY when the config gives the institution
    exactly one real adviser key, else the institution itself."""
    inst, adv = _split_entity(ent)
    if adv:
        return f"adviser:{adv}"
    keys = firm_keys.get(inst, set())
    return f"adviser:{next(iter(keys))}" if len(keys) == 1 else f"institution:{inst}"


def _firm_groups(rows: list, firm_keys: dict[str, set], extra=()) -> list[list]:
    """Candidate rows grouped by (firm, theme, *extra fields): one adviser filed under two
    institutions (`harris_oakmark` and `natixis/HARRIS_ASSOCIATES`) is one entity, not two.
    Groups come out in first-seen order, members in input order."""
    groups: dict = {}
    for r in rows:
        groups.setdefault((firm_of(r["entity"], firm_keys), r["theme"],
                           *(r[k] for k in extra)), []).append(r)
    return list(groups.values())


def _merged(best: dict, members: list) -> dict:
    """`best` (the member kept) reporting every entity and institution of the group."""
    best["entities"] = sorted({m["entity"] for m in members})
    best["institution_ids"] = sorted({_split_entity(m["entity"])[0] for m in members})
    return best


def _reproduce_peers(ent: str, theme: str, year: int) -> str:
    inst, adv = _split_entity(ent)
    cmd = f"glasshouse ask peers theme={theme} year={year} min_managers={MIN_MANAGERS}"
    cmd += f" institution={inst}"
    return cmd + (f" adviser={adv}" if adv else "")


def _rate(votes) -> float:
    votes = list(votes)
    return sum(1 for v in votes if v == "FOR") / len(votes)


# ------------------------------------------------------------------------- S3

def _vs_peers(ent: str, ballots: set, by_ent: dict) -> tuple[float, float, int]:
    """(entity_rate, peer_median, n_peers) over `ballots`, each peer on its overlap."""
    mine = by_ent[ent]
    rates = []
    for other, theirs in by_ent.items():
        if other == ent:
            continue
        common = ballots & theirs.keys()
        if len(common) >= MIN_OVERLAP:
            rates.append(_rate(theirs[b][0] for b in common))
    rate = _rate(mine[b][0] for b in ballots)
    return rate, (statistics.median(rates) if rates else float("nan")), len(rates)


def s3_peer_outliers(eng: engine.Engine, year: int | None = None,
                    include_ambiguous: bool = False) -> dict:
    out, low_match, n_tested = [], [], 0
    firm_keys = _firm_keys(eng)
    catch_pids, catch_ents, amb_pids, dup_dropped = set(), set(), set(), []
    # proposal ids of share-class rows folded into their ballot, and of MIXED ballots: sets,
    # because one ballot tagged with two themes is read once per theme
    collapsed_pids: set = set()
    mixed_pids: set = set()
    for theme in engine.THEMES:
        join, w, p = eng._where(theme=theme, year=year)
        raw = eng.db.execute(
            f"SELECT p.*, {engine._ENTITY.format('p')} ent FROM proposals p {join} "
            f"WHERE {w} ORDER BY p.proposal_id", p).fetchall()
        prefer: dict = defaultdict(set)
        for r in raw:
            prefer[r["ballot_key"]].add(r["ent"])
        cb = engine.collapse_ballots(raw, {k: len(v) for k, v in prefer.items()})
        kept = {b["row"]["proposal_id"] for b in cb}
        collapsed_pids |= {r["proposal_id"] for r in raw} - kept
        mixed_pids |= {b["row"]["proposal_id"] for b in cb if b["position"] == "MIXED"}
        find = engine.ballot_linker(cb)       # the same cross-manager links as `peers`
        rows = [{"pid": b["row"]["proposal_id"], "y": b["row"]["year"],
                 "bk": find(b["row"]["ballot_key"]), "own_bk": b["row"]["ballot_key"],
                 "d": b["row"]["description"],
                 "ent": b["row"]["ent"], "pos": b["position"],
                 "wb": b["row"]["weight_basis"]}
                for b in cb if b["position"] in ("FOR", "AGAINST")]
        ballots = defaultdict(lambda: defaultdict(dict))        # year -> bk -> ent -> row
        decided = defaultdict(lambda: defaultdict(set))         # year -> ent -> proposal ids
        for r in rows:
            if r["y"] is None:
                continue
            if is_catch_all(r["ent"]):
                catch_pids.add(r["pid"])
                catch_ents.add(r["ent"])
                continue
            if not include_ambiguous and AMBIGUOUS_POLARITY.search(r["d"] or ""):
                amb_pids.add(r["pid"])
                continue
            decided[r["y"]][r["ent"]].add(r["pid"])
            if r["bk"] is not None:
                ballots[r["y"]][r["bk"]][r["ent"]] = (r["pos"], r["pid"], r["wb"] == "lines",
                                                      r["own_bk"])
        for y, bks in ballots.items():
            # each adviser key once: of several entities of one adviser key keep the one with most ballots
            size = defaultdict(int)
            for v in bks.values():
                for e in v:
                    size[e] += 1
            keep: dict[str, str] = {}
            for e in sorted(size, key=lambda e: (-size[e], e)):
                keep.setdefault(firm_of(e, firm_keys), e)
            dropped = {e for e in size if keep[firm_of(e, firm_keys)] != e}
            dup_dropped += [(theme, y, e) for e in sorted(dropped)]
            shared = {bk: {e: x for e, x in v.items() if e not in dropped}
                      for bk, v in bks.items()}
            shared = {bk: v for bk, v in shared.items() if len(v) >= MIN_MANAGERS}
            legacy = {bk for bk, v in shared.items() if any(x[2] for x in v.values())}
            by_ent = defaultdict(dict)
            for bk, v in shared.items():
                for ent, row in v.items():
                    by_ent[ent][bk] = row
            for ent, mine in by_ent.items():
                if len(mine) < MIN_BALLOTS:
                    continue
                allb = set(mine)
                rate, med, n_peers = _vs_peers(ent, allb, by_ent)
                if n_peers < MIN_PEERS:
                    continue
                n_tested += 1
                gap = (rate - med) * 100
                if abs(gap) < GAP_PP:
                    continue
                exb = allb - legacy
                ex = None
                if exb:
                    ex = _vs_peers(ent, exb, by_ent)
                ex_gap = (ex[0] - ex[1]) * 100 if ex and ex[2] >= MIN_PEERS else None
                deviating = sorted(
                    (mine[bk][1], mine[bk][3]) for bk in allb
                    if (mine[bk][0] == "FOR") != (_rate(
                        v[0] for e2, v in shared[bk].items() if e2 != ent) > 0.5))
                ex_ids = deviating[:3]
                n_total = len(decided[y][ent])
                n_matched = len({mine[bk][1] for bk in allb})
                match_rate = n_matched / n_total if n_total else 0.0
                row = {
                    "screen": "S3", "entity": ent, "theme": theme, "year": y,
                    "n_ballots": len(allb), "entity_rate": round(rate, 4),
                    "peer_median": round(med, 4), "n_peers": n_peers,
                    "gap_pp": round(gap, 2),
                    "score": round(abs(gap) * math.sqrt(len(allb)), 2),
                    "match_rate": round(match_rate, 4), "n_matched": n_matched,
                    "n_theme_year_proposals": n_total,
                    "includes_legacy": bool(allb & legacy),
                    "n_legacy_ballots": len(allb & legacy),
                    "n_ballots_ex_legacy": len(exb),
                    "entity_rate_ex_legacy": round(ex[0], 4) if ex else None,
                    "peer_median_ex_legacy": round(ex[1], 4) if ex else None,
                    "gap_pp_ex_legacy": round(ex_gap, 2) if ex_gap is not None else None,
                    "holds_without_legacy": bool(
                        ex_gap is not None and len(exb) >= MIN_BALLOTS
                        and abs(ex_gap) >= GAP_PP and (ex_gap > 0) == (gap > 0)),
                    "example_proposal_ids": [i for i, _ in ex_ids],
                    "example_ballot_keys": [k for _, k in ex_ids],
                    "reproduce": [_reproduce_peers(ent, theme, y)]}
                (out if match_rate >= MIN_MATCH_RATE else low_match).append(row)
    for lst in (out, low_match):
        lst.sort(key=lambda c: (-c["score"], c["entity"], c["theme"], c["year"]))
    return {"screen": "S3", "year": year, "candidates": out, "matched_funds": [],
            "n_tested": n_tested,
            "low_match": low_match, "excluded_catch_all": len(catch_pids),
            "excluded_catch_all_entities": len(catch_ents),
            "n_ambiguous_excluded": len(amb_pids),
            "duplicate_firm_entities_dropped": len(dup_dropped),
            "share_class_rows_collapsed": len(collapsed_pids), "mixed": len(mixed_pids)}


# ------------------------------------------------------------------------- S5

def _series_names(eng: engine.Engine) -> dict[str, tuple[str, str]]:
    return eng.series_names()


def _esg_series(eng: engine.Engine) -> dict[str, dict]:
    """series_id -> {institution, name} for series whose latest name matches ESG_NAME."""
    return {sid: {"institution": iid, "name": name}
            for sid, (name, iid) in sorted(_series_names(eng).items()) if esg_name(name)}


def _bulk_lines(eng: engine.Engine, props: dict[int, dict], names: dict) -> dict[int, list]:
    """The fund lines behind each proposal in `props` (the engine's bulk loader, which
    follows the matching rules of `Engine.fund_votes`; a test pins the two together)."""
    return eng.bulk_fund_lines(props, names)


def _positions(lines) -> dict[str, tuple[str, str | None]]:
    """series -> (FOR|AGAINST, name) for series whose decided lines all agree."""
    seen: dict[str, set] = defaultdict(set)
    names: dict[str, str | None] = {}
    for ln in lines:
        hv = (ln["how_voted"] or "").upper()
        if hv in ("FOR", "AGAINST", "WITHHOLD"):
            seen[ln["fund_series"]].add("FOR" if hv == "FOR" else "AGAINST")
            names[ln["fund_series"]] = ln["fund_series_name"]
    return {s: (next(iter(v)), names[s]) for s, v in seen.items() if len(v) == 1}


def s5_label(gap_pp: float) -> str:
    """`differs`: the ESG-named fund votes at least 15 pp MORE favourably than its house;
    `with_house`: within 5 pp of it, or below; otherwise `between`."""
    if gap_pp >= S5_DIFFERS_PP:
        return "differs"
    return "with_house" if gap_pp <= S5_TOLERANCE * 100 else "between"


def _dedupe(rows: list) -> tuple[list, int, int]:
    """One row per real ballot, lowest proposal id first: the same item under two proposal
    ids (engine.proposal_key) counts once, and so do the share classes of one ballot
    (engine.share_class_key). A ballot whose classes the series voted differently is MIXED
    and dropped from the rate. Returns (kept, rows removed, MIXED ballots dropped)."""
    seen, first = set(), []
    for r in sorted(rows, key=lambda r: r[0]):
        k = engine.proposal_key(r[1])
        if k not in seen:
            seen.add(k)
            first.append(r)
    classes: dict[tuple, list] = {}
    for r in first:
        classes.setdefault(engine.share_class_key(r[1]), []).append(r)
    kept = [c[0] for c in classes.values() if len({x[2] for x in c}) == 1]
    return kept, len(rows) - len(classes), len(classes) - len(kept)


def _s5_row(*, kind, ent, sid, name, theme, rows, n_peers, compared_with, collapsed,
            by_year=None) -> dict | None:
    """One candidate from `rows` = [(proposal id, proposal, position, comparison FOR-rate)]
    already de-duplicated; None under the 30-ballot floor."""
    n = len(rows)
    if n < MIN_BALLOTS:
        return None
    rate = _rate(r[2] for r in rows)
    med = sum(r[3] for r in rows) / n
    gap = round((rate - med) * 100, 2)
    label = s5_label(gap)
    legacy = [r for r in rows if r[1]["weight_basis"] == "lines"]
    ex = [r for r in rows if r[1]["weight_basis"] != "lines"]
    ex_rate = _rate(r[2] for r in ex) if ex else None
    ex_med = sum(r[3] for r in ex) / len(ex) if ex else None
    ex_gap = round((ex_rate - ex_med) * 100, 2) if ex else None
    deviating = sorted((r[0], r[1]["ballot_key"]) for r in rows
                       if (r[2] == "FOR") != (r[3] > 0.5)) or sorted(
        (r[0], r[1]["ballot_key"]) for r in rows)
    ex_ids = deviating[:3]
    repro = []
    if kind == "series":
        repro.append(f"glasshouse ask fund_record series_id={sid}"
                     + ("" if theme == "pooled" else f" theme={theme}")
                     + ("" if by_year is None else f" year={by_year}"))
    repro += [f"glasshouse ask fund_votes proposal_id={i}" for i, _ in ex_ids]
    return {
        "screen": "S5", "kind": kind, "label": label, "pooled": theme == "pooled",
        "by_year": by_year is not None,
        "entity": ent, "series_id": sid, "series_name": name, "theme": theme,
        "compared_with": compared_with,
        "year": ",".join(str(y) for y in sorted({r[1]["year"] for r in rows if r[1]["year"]})),
        "n_ballots": n, "entity_rate": round(rate, 4), "peer_median": round(med, 4),
        "n_peers": n_peers, "gap_pp": gap,
        "score": round(((rate - med) if label != "with_house" else (med - rate))
                       * 100 * math.sqrt(n), 2),
        "n_collapsed_duplicates": collapsed,
        "includes_legacy": bool(legacy), "n_legacy_ballots": len(legacy),
        "n_ballots_ex_legacy": len(ex),
        "entity_rate_ex_legacy": round(ex_rate, 4) if ex else None,
        "peer_median_ex_legacy": round(ex_med, 4) if ex else None,
        "gap_pp_ex_legacy": ex_gap,
        "holds_without_legacy": bool(ex) and len(ex) >= MIN_BALLOTS and (
            s5_label(ex_gap) == label),
        "example_proposal_ids": [i for i, _ in ex_ids],
        "example_ballot_keys": [k for _, k in ex_ids],
        "reproduce": repro}


def _year_views(rows: list):
    """(by_year, rows) for the all-years view and, when the rows span several years, for
    each year alone: a pooled rate hides dated changes."""
    yield None, rows
    years = sorted({r[1]["year"] for r in rows if r[1]["year"]})
    if len(years) > 1:
        for y in years:
            yield y, [r for r in rows if r[1]["year"] == y]


def _ballots_of(props: dict, pids) -> dict:
    """One entity's ballots: class key (share classes folded, adviser left out so two
    entities of one institution line up) -> (lowest proposal id, position or MIXED).
    The same item under two proposal ids is one ballot too."""
    groups: dict[tuple, list] = {}
    for pid in sorted(pids):
        k = engine.share_class_key(props[pid])
        groups.setdefault(k[:1] + k[2:] if k[0] != "single" else engine.proposal_key(props[pid]),
                          []).append(pid)
    out = {}
    for k, ps in groups.items():
        pos = {props[p]["position"] for p in ps}
        out[k] = (ps[0], pos.pop() if len(pos) == 1 else "MIXED")
    return out


def _is_esg_group(ent: str, member_names: set) -> bool:
    """An ESG adviser group: its adviser key ends _SUSTAINABILITY, _SOCIAL, _ESG or
    _SUSTAINABLE, or every one of its series carries an ESG name."""
    _, adv = _split_entity(ent)
    if adv and ESG_GROUP_KEY.search(adv):
        return True
    return bool(member_names) and all(esg_name(n) for n in member_names)


def s5_esg_funds(eng: engine.Engine, year: int | None = None,
                 include_ambiguous: bool = False) -> dict:
    esg = _esg_series(eng)
    matched = [{"series_id": s, "institution": v["institution"], "series_name": v["name"]}
               for s, v in esg.items()]
    insts = {v["institution"] for v in esg.values()}
    empty = {"screen": "S5", "year": year, "candidates": [], "matched_funds": matched,
             "summary": _s5_summary([]), "n_collapsed_duplicates": 0,
             "excluded_catch_all": 0, "excluded_catch_all_entities": 0,
             "n_ambiguous_excluded": 0, "mixed_series_ballots": 0}
    if not insts:
        return empty
    iso = iso_meeting_date("v.meeting_date")
    seen_pairs: set = set()          # (institution, cusip|issuer, ISO date) an ESG series voted
    ids = ",".join("?" * len(esg))
    for r in eng.ledger.execute(
            f"SELECT f.institution_id i, UPPER(TRIM(v.cusip)) c, v.issuer_name n, {iso} d "
            f"FROM votes v JOIN filings f ON f.accession = v.accession "
            f"WHERE v.vote_series IN ({ids}) AND v.vote_source = 'SECURITY HOLDER' "
            f"AND v.is_duplicate = 0 AND {NON_LEGACY_VOTE_SQL}", list(esg)):
        seen_pairs.add((r["i"], r["c"], r["d"]))
        seen_pairs.add((r["i"], r["n"], r["d"]))
    props: dict[int, dict] = {}
    catch_pids, catch_ents, amb_pids = set(), set(), set()
    for theme in ES_THEMES:
        join, w, p = eng._where(theme=theme, year=year)
        for r in eng.db.execute(
                f"SELECT p.*, {engine._ENTITY.format('p')} ent FROM proposals p {join} "
                f"WHERE {w}", p):
            if r["institution_id"] in insts and (
                    (r["institution_id"], r["cusip"], r["meeting_date"]) in seen_pairs
                    or (r["institution_id"], r["issuer_name"], r["meeting_date"]) in seen_pairs):
                if is_catch_all(r["ent"]):
                    catch_pids.add(r["proposal_id"])
                    catch_ents.add(r["ent"])
                    continue
                if not include_ambiguous and AMBIGUOUS_POLARITY.search(r["description"] or ""):
                    amb_pids.add(r["proposal_id"])
                    continue
                row = props.setdefault(r["proposal_id"], dict(r) | {"themes_es": set()})
                row["themes_es"].add(theme)
    all_lines = _bulk_lines(eng, props, _series_names(eng))
    members: dict[str, set] = defaultdict(set)      # entity -> names of its series seen
    acc: dict[tuple, dict] = defaultdict(lambda: {"props": [], "others": set()})
    for pid in sorted(props):
        pr = props[pid]
        for ln in all_lines.get(pid, ()):
            members[pr["ent"]].add(ln["fund_series_name"])
        pos = _positions(all_lines.get(pid, ()))
        other = {s: v[0] for s, v in pos.items() if not esg_name(v[1])}
        if not other:
            continue
        o_for = _rate(other.values())
        for s, (position, name) in pos.items():
            if esg_name(name):
                a = acc[(pr["ent"], s, name)]
                a["props"].append((pid, pr, position, o_for))
                a["others"] |= set(other)
    # One series' item is counted once however many adviser keys it was filed under:
    # kept under an ESG adviser group if it has one, else under the lowest key.
    def _pref(ent):
        adv = _split_entity(ent)[1]
        return (0 if adv and ESG_GROUP_KEY.search(adv) else 1 if adv else 2, ent)
    owner: dict[tuple, str] = {}
    for (ent, sid, _name), a in acc.items():
        for r in a["props"]:
            k = (sid, engine.proposal_key(r[1]))
            if k not in owner or _pref(ent) < _pref(owner[k]):
                owner[k] = ent
    out, collapsed_total, mixed_total = [], 0, 0
    for (ent, sid, name), a in acc.items():
        mine_rows = [r for r in a["props"] if owner[(sid, engine.proposal_key(r[1]))] == ent]
        cross = len(a["props"]) - len(mine_rows)
        pooled_collapsed = 0
        for theme in (*ES_THEMES, "pooled"):
            trows = [r for r in mine_rows if theme == "pooled" or theme in r[1]["themes_es"]]
            trows, collapsed, mixed = _dedupe(trows)
            if theme == "pooled":
                pooled_collapsed = collapsed + cross
                mixed_total += mixed
            for by_year, yrows in _year_views(trows):
                row = _s5_row(kind="series", ent=ent, sid=sid, name=name, theme=theme,
                              rows=yrows, n_peers=len(a["others"]), compared_with=ent,
                              collapsed=collapsed, by_year=by_year)
                if row:
                    out.append(row)
        collapsed_total += pooled_collapsed
    # ESG adviser groups against the same institution's main group, same items
    by_ent: dict[str, list] = defaultdict(list)
    for pid in sorted(props):
        by_ent[props[pid]["ent"]].append(pid)
    esg_groups = {e for e in by_ent if _split_entity(e)[1]
                  and _is_esg_group(e, members.get(e, set()))}
    for g in sorted(esg_groups):
        inst = _split_entity(g)[0]
        mine = _ballots_of(props, by_ent[g])
        best = None
        for m in sorted(e for e in by_ent if e != g and _split_entity(e)[0] == inst
                        and e not in esg_groups):
            overlap = len(mine.keys() & _ballots_of(props, by_ent[m]).keys())
            if overlap and (best is None or overlap > best[0]):
                best = (overlap, m)
        if not best:
            continue
        main = _ballots_of(props, by_ent[best[1]])
        for theme in (*ES_THEMES, "pooled"):
            rows, kept = [], 0
            for k, (pid, gpos) in sorted(mine.items(), key=lambda kv: kv[1][0]):
                pr, mp = props[pid], main.get(k)
                if theme != "pooled" and theme not in pr["themes_es"]:
                    continue
                kept += 1
                if mp and gpos in ("FOR", "AGAINST") and mp[1] in ("FOR", "AGAINST"):
                    rows.append((pid, pr, gpos, 1.0 if mp[1] == "FOR" else 0.0))
                elif theme == "pooled" and "MIXED" in (gpos, mp[1] if mp else None):
                    mixed_total += 1
            n_dup = sum(1 for p in by_ent[g] if theme == "pooled" or theme in props[p]["themes_es"]) - kept
            for by_year, yrows in _year_views(rows):
                row = _s5_row(kind="group", ent=g, sid="", name=_split_entity(g)[1], theme=theme,
                              rows=yrows, n_peers=1, compared_with=best[1], collapsed=n_dup,
                              by_year=by_year)
                if row:
                    out.append(row)
    out.sort(key=lambda c: (-c["score"], c["entity"], c["series_id"], c["theme"], c["year"]))
    return {"screen": "S5", "year": year, "candidates": out, "matched_funds": matched,
            "n_tested": len(out),
            "summary": _s5_summary(out), "n_collapsed_duplicates": collapsed_total,
            "excluded_catch_all": len(catch_pids),
            "excluded_catch_all_entities": len(catch_ents),
            "n_ambiguous_excluded": len(amb_pids),
            "share_class_rows_collapsed": collapsed_total,
            "mixed_series_ballots": mixed_total}


def _s5_summary(cands: list) -> str:
    rows = [c for c in cands if c["kind"] == "series" and c["pooled"] and not c["by_year"]]
    n = {k: sum(1 for c in rows if c["label"] == k) for k in ("with_house", "differs", "between")}
    return (f"{len(rows)} ESG-named series with ≥30 ballots: {n['with_house']} with house "
            f"(±5pp), {n['differs']} differ (+15pp or more), {n['between']} between")


# ------------------------------------------------------------------------- S2 / S1

S2_MAX_RATE = 0.40
S1_MIN_MOVE_PP = 10.0
S1_WINDOW_DAYS = 365
S1_REFLOW = 0.8
S1_PEER_MIN = 10          # ballots per side a peer needs to count in S1's peer change
S2_MIN_GAP_PP = 20.0      # S2: entity rate this far below the same-ballot peer median

# FTS terms that fetch a theme's policy sentences from `say_vs_do` (the tool's own matching),
# each narrowed to sentences that talk about support so its 8-sentence cap is not spent elsewhere.
_SUPPORT_FTS = "(support OR supports OR vote OR favor OR favour)"
S2_FTS = {
    "anti-corruption": "(corruption OR bribery OR ethics)",
    "human-rights": '("human rights")',
    "climate": "(climate OR emissions)",
    "lobbying-disclosure": '(lobbying OR "political spending" OR "political contributions")',
    "board-diversity": "(diversity OR diverse)",
    "nature": "(deforestation OR biodiversity OR water)",
    "labor-rights": '("labor rights" OR "labour rights" OR workforce OR "human capital")',
}

# The sentence itself says "we / the adviser / the funds generally support (vote for) ... proposals".
_STANCE = re.compile(
    r"^\W*(?:[\w.]\)?\s+)?(?:in general,?\s+|as a general (?:rule|matter),?\s+)?"
    r"(?:we|it|they|the\s+(?:\w+\s+){0,3}?(?:advis[eo]rs?|managers?|firm|funds?|committee|team|trusts?)"
    r"|(?:[A-Z][\w.&']*\s+){1,5}?)(?:,?\s*(?:therefore|also),?)?\s*(?:will\s+)?"
    r"(?:generally|typically|usually|normally|always)\s+(?:will\s+|to\s+)?(?:be\s+)?"
    r"(?:supports?|supportive\s+of|votes?\s+(?:for|in\s+favou?r\s+of))\b(?P<what>.*)", re.IGNORECASE | re.DOTALL)
_ASKED = re.compile(r"\b(?:proposals?|resolutions?|requests?)\b", re.IGNORECASE)
# A condition, a doubt or another subject anywhere in the sentence: precision first.
STANCE_HEDGE = re.compile(
    r"\b(?:against|oppos\w+|not|no|never|cannot|neither|nor|few|unless|except\w*|case[\s-]by[\s-]case|only"
    r"|if|when|whenever|where|provided|providing|rarely|but|however|although|though|while|may|might|could"
    r"|consider\w*|depend\w*|subject\s+to|(?:as|so)\s+long\s+as|to\s+the\s+extent|end(?:s|ing)?|cease|stop"
    r"|withdraw\w*|rescind\w*|abandon\w*|eliminat\w+|repeal\w*|limit(?:s|ing)?|(?:supported|recommended"
    r"|endorsed|put\s+forward|proposed|submitted|sponsored)\s+by\s+(?:the\s+)?(?:\S+\s+){0,2}?(?:board|management)"
    r"|management(?:'s)?\s+(?:proposals?|recommend\w+)|management\s+puts?)\b|n't\b", re.IGNORECASE)


def stated_support(theme: str, sentence: str) -> bool:
    """A policy sentence that says without a condition that the manager generally supports
    proposals on the theme. Anything else, however friendly, promises nothing."""
    m = _STANCE.match(sentence)
    rx = "|".join(POLICY_THEMES[theme]["commitment"])
    return bool(m and _ASKED.search(m["what"]) and re.search(rx, m["what"], re.IGNORECASE)
                and not STANCE_HEDGE.search(sentence))


def _snippet(rx, text: str, width: int = 90) -> str:
    """The stretch of a (possibly very long) policy sentence around the first match, so a
    reader sees WHY it matched the theme."""
    m = re.search(getattr(rx, "pattern", rx), text, re.IGNORECASE)
    if not m:
        return text[:2 * width]
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return ("..." if a else "") + text[a:b] + ("..." if b < len(text) else "")


_TARGET = re.compile(r"\b(?:targets?|goals?|reduc\w+|phase[\s-]?out|science[\s-]based|cut)\b",
                     re.IGNORECASE)
_PLAN = re.compile(r"\b(?:transition|plans?|pathways?|roadmap|strateg\w+)\b", re.IGNORECASE)
_DISCLOSURE = re.compile(r"\b(?:report\w*|disclos\w*|transparen\w*|assess\w*|audit\w*|"
                         r"review|analysis|quantif\w+|publish\w*)\b", re.IGNORECASE)
_STANCE_DISCLOSURE = re.compile(r"\b(?:report\w*|disclos\w*|transparen\w*)\b", re.IGNORECASE)


def proposal_type(description: str | None) -> str:
    """Coarse class of a proposal's wording: target (targets, goals, reductions), plan
    (transition plans, pathways, strategy), disclosure (reports, disclosure), else other.
    First match wins in that order, so 'Report on Transition Plan' is a plan."""
    d = description or ""
    if _TARGET.search(d):
        return "target"
    if _PLAN.search(d):
        return "plan"
    if _DISCLOSURE.search(d):
        return "disclosure"
    return "other"


def kinds_promised(sentence: str) -> set[str]:
    """The kinds of proposal (`proposal_type`) a stated support is about; empty = it names none."""
    return {k for k, rx in (("target", _TARGET), ("plan", _PLAN), ("disclosure", _DISCLOSURE))
            if rx.search(sentence)}


def stance_is_disclosure(sentence: str) -> bool:
    """Is a stated-support sentence's object disclosure/reporting?"""
    return bool(_STANCE_DISCLOSURE.search(sentence))


def _peer_control(eligible: list, own_firm: str, firm_keys: dict, by_bk: dict):
    """Same-ballot peer control for an entity's decided ballots: (n_shared, entity FOR-rate on
    them, median peer FOR-rate, n_peers), or None. A shared ballot is one >= MIN_MANAGERS
    firms voted FOR/AGAINST."""
    own, peers = [], defaultdict(list)
    for b in eligible:
        link = getattr(by_bk, "find", lambda k: k)
        keys = [k for k in {link(r["ballot_key"]) for r in b["rows"]} if k in by_bk]
        if not keys:
            continue
        bk = max(sorted(keys), key=lambda k: len(by_bk[k]))
        others: dict = {}
        for e, x in sorted(by_bk[bk].items()):
            f = firm_of(e, firm_keys)
            if f != own_firm:
                others.setdefault(f, x["pos"])
        if len(others) + 1 < MIN_MANAGERS:
            continue
        own.append(b["position"] == "FOR")
        for f, pos in others.items():
            peers[f].append(pos == "FOR")
    rates = [sum(v) / len(v) for v in peers.values() if len(v) >= MIN_OVERLAP]
    if not own or len(rates) < MIN_PEERS:
        return None
    return len(own), sum(own) / len(own), statistics.median(rates), len(rates)


def _decided_rate(ballots) -> float | None:
    f = sum(1 for b in ballots if b["position"] == "FOR")
    a = sum(1 for b in ballots if b["position"] == "AGAINST")
    return f / (f + a) if f + a else None


def _version_groups(eng: engine.Engine):
    """(institution, adviser-or-None, scope) for every policy document owner; None scope
    for an institution whose advisers do not differ. A multi-adviser institution's version
    without a (real) adviser key cannot be paired with votes and is yielded as unpaired."""
    unpaired = 0
    out = []
    for r in eng.db.execute("SELECT DISTINCT institution_id, adviser FROM policy_versions "
                            "WHERE n_sentences >= ? ORDER BY 1, 2", (engine.READABLE_MIN,)):
        iid, adv = r["institution_id"], r["adviser"]
        if eng.advisers_of(iid)["multi"]:
            if adv is None or adv in CATCH_ALL:
                unpaired += 1
                continue
            out.append((iid, adv, adv))
        else:
            out.append((iid, adv, None))
    return out, unpaired


def s2_say_vs_do(eng: engine.Engine, year: int | None = None,
                 include_ambiguous: bool = False) -> dict:
    out, amb_pids, catch_pids, catch_ents = [], set(), set(), set()
    n_gap = n_stance = collapsed_rows = mixed_ballots = 0
    groups, unpaired = _version_groups(eng)
    firm_keys = _firm_keys(eng)
    peer_stats = {"collapsed": 0, "mixed": 0, "catch": set(), "amb": set()}
    theme_bks: dict = {}
    n_no_control = n_tested = 0
    for iid, adv, sc in groups:
        ent = f"{iid}/{adv}" if adv else iid
        for theme in S2_FTS:
            try:
                env = eng.say_vs_do(iid, f"{S2_FTS[theme]} AND {_SUPPORT_FTS}", theme=theme,
                                    adviser=sc)
            except ValueError:
                unpaired += 1
                break
            stances = [(v, [s for s in v["said"] if stated_support(theme, s)])
                       for v in env["result"]]
            stances = [(v, s) for v, s in stances if s]
            if not stances:
                continue
            join, w, p = eng._where(institution=iid, theme=theme, adviser=sc, year=year)
            rows = eng.db.execute(
                f"SELECT p.*, {engine._ENTITY.format('p')} ent FROM proposals p {join} "
                f"WHERE {w} ORDER BY p.proposal_id", p).fetchall()
            for v, said in stances:
                n_stance += 1
                if v["archive_gap"]:
                    n_gap += 1
                    continue
                until = v["in_force_until"] or "9999-12-31"
                win, amb_rows = [], []
                for r in rows:
                    if not v["in_force_from"] <= r["meeting_date"] < until:
                        continue
                    if is_catch_all(r["ent"]):
                        catch_pids.add(r["proposal_id"])
                        catch_ents.add(r["ent"])
                    elif not include_ambiguous and AMBIGUOUS_POLARITY.search(r["description"] or ""):
                        amb_pids.add(r["proposal_id"])
                        amb_rows.append(r)
                    else:
                        win.append(r)
                bl = engine.collapse_ballots(win)
                collapsed_rows += len(win) - len(bl)
                mixed_ballots += sum(1 for b in bl if b["position"] == "MIXED")
                dec_all = [b for b in bl if b["position"] in ("FOR", "AGAINST")]
                abl = [b for b in engine.collapse_ballots(amb_rows)
                       if b["position"] in ("FOR", "AGAINST")]
                mix = defaultdict(int)
                for b in dec_all:
                    mix[proposal_type(b["row"]["description"])] += 1
                disclosure = any(stance_is_disclosure(t) for t in said)
                dec = ([b for b in dec_all if proposal_type(b["row"]["description"]) == "disclosure"]
                       if disclosure else dec_all)
                n = len(dec)
                if n < MIN_BALLOTS:
                    continue
                n_for = sum(1 for b in dec if b["position"] == "FOR")
                n_against = n - n_for
                n_tested += 1
                rate = n_for / n
                if rate > S2_MAX_RATE:
                    continue
                if theme not in theme_bks:
                    theme_bks[theme] = _theme_ballots(eng, theme, include_ambiguous, peer_stats)
                firm = firm_of(rows[0]["ent"], firm_keys) if rows else None
                ctl = _peer_control(dec, firm, firm_keys, theme_bks[theme])
                if ctl is None or ctl[0] < MIN_BALLOTS:
                    n_no_control += 1
                    continue
                n_shared, shared_rate, med, n_peers = ctl
                gap = (shared_rate - med) * 100
                if gap > -S2_MIN_GAP_PP:
                    continue
                ex = [b for b in dec if b["row"]["weight_basis"] != "lines"]
                ex_rate = _decided_rate(ex)
                ex_ctl = _peer_control(ex, firm, firm_keys, theme_bks[theme]) if ex else None
                legacy = len(dec) - len(ex)
                ex_ids = sorted(b["row"]["proposal_id"] for b in dec if b["position"] == "AGAINST")[:3]
                all_dec = dec_all + abl
                out.append({
                    "screen": "S2", "entity": ent, "theme": theme,
                    "year": f"{v['in_force_from']}..{v['in_force_until'] or 'latest'}",
                    "version_id": v["commitment_id"], "doc_label": v["doc_label"],
                    "in_force_from": v["in_force_from"], "in_force_until": v["in_force_until"],
                    "window_days": v["window_days"], "said": said[:3],
                    "said_context": [_snippet(_STANCE, t) for t in said[:3]],
                    "basis": "disclosure" if disclosure else "all",
                    "full_theme_n": len(dec_all),
                    "full_theme_rate": round(_decided_rate(dec_all), 4),
                    "type_mix": dict(sorted(mix.items())),
                    "n_ballots": n, "for": n_for, "against": n_against,
                    "mixed": sum(1 for b in bl if b["position"] == "MIXED"),
                    "n_ambiguous_ballots": len(abl),
                    "entity_rate_with_ambiguous": round(_decided_rate(all_dec), 4),
                    "entity_rate": round(rate, 4), "peer_median": round(med, 4),
                    "n_peers": n_peers, "n_shared": n_shared,
                    "entity_rate_shared": round(shared_rate, 4),
                    "gap_pp": round(gap, 2),
                    "score": round(-gap * math.sqrt(n_shared), 2),
                    "includes_legacy": bool(legacy), "n_legacy_ballots": legacy,
                    "n_ballots_ex_legacy": len(ex),
                    "entity_rate_ex_legacy": round(ex_rate, 4) if ex_rate is not None else None,
                    "holds_without_legacy": bool(
                        ex_rate is not None and len(ex) >= MIN_BALLOTS and ex_rate <= S2_MAX_RATE
                        and ex_ctl is not None and ex_ctl[0] >= MIN_BALLOTS
                        and (ex_ctl[1] - ex_ctl[2]) * 100 <= -S2_MIN_GAP_PP),
                    "example_proposal_ids": ex_ids,
                    "reproduce": [f"glasshouse ask say_vs_do institution={iid} "
                                  f"query={S2_FTS[theme]!r} theme={theme}"
                                  + (f" adviser={sc}" if sc else "")]})
    out.sort(key=lambda c: (-c["score"], c["entity"], c["theme"], c["version_id"]))
    return {"screen": "S2", "year": year, "candidates": out, "matched_funds": [],
            "n_tested": n_tested, "n_stance_versions": n_stance, "n_archive_gap_excluded": n_gap,
            "n_no_peer_control": n_no_control,
            "n_unpaired_skipped": unpaired,
            "excluded_catch_all": len(catch_pids), "excluded_catch_all_entities": len(catch_ents),
            "n_ambiguous_excluded": len(amb_pids),
            "share_class_rows_collapsed": collapsed_rows, "mixed": mixed_ballots}


class _Linked(defaultdict):
    """bk -> {entity: ballot}; `.find` maps any ballot_key to the root key it is filed under."""
    find = staticmethod(lambda k: k)


def _theme_ballots(eng: engine.Engine, theme: str, include_ambiguous: bool, stats: dict) -> dict:
    """bk -> {entity: ballot} for the theme's decided, non catch-all, non ambiguous ballots
    (share classes collapsed as S3 does); each ballot is a dict of position/date/legacy/pid."""
    join, w, p = eng._where(theme=theme)
    raw = eng.db.execute(
        f"SELECT p.*, {engine._ENTITY.format('p')} ent FROM proposals p {join} "
        f"WHERE {w} ORDER BY p.proposal_id", p).fetchall()
    prefer: dict = defaultdict(set)
    for r in raw:
        prefer[r["ballot_key"]].add(r["ent"])
    cb = engine.collapse_ballots(raw, {k: len(v) for k, v in prefer.items()})
    stats["collapsed"] += len(raw) - len(cb)
    stats["mixed"] += sum(1 for b in cb if b["position"] == "MIXED")
    by_bk = _Linked(dict)
    by_bk.find = find = engine.ballot_linker(cb)     # same cross-manager links as `peers`
    for b in cb:
        r = b["row"]
        if b["position"] not in ("FOR", "AGAINST") or r["ballot_key"] is None:
            continue
        if is_catch_all(r["ent"]):
            stats["catch"].add(r["proposal_id"])
            stats.setdefault("catch_ents", set()).add(r["ent"])
            continue
        if not include_ambiguous and AMBIGUOUS_POLARITY.search(r["description"] or ""):
            stats["amb"].add(r["proposal_id"])
            continue
        root = find(r["ballot_key"])
        by_bk[root][r["ent"]] = {
            "bk": root, "pos": b["position"], "date": r["meeting_date"],
            "legacy": r["weight_basis"] == "lines", "pid": r["proposal_id"],
            "inst": r["institution_id"], "adv": r["adviser"], "ent": r["ent"]}
    return by_bk


def _side(mine: list, by_bk: dict, firm: str, firm_keys: dict, start: str, end: str,
          with_legacy: bool) -> dict:
    """The entity's FOR-rate on peer ballots (>= 3 firms) dated [start, end), and each other
    firm's own FOR list over those same ballots (`peers`: firm -> [bool]; a firm with two
    entities on one ballot counts once, the first by name)."""
    own, pids, peers = [], [], defaultdict(list)
    for b in mine:
        if not start <= b["date"] < end or (b["legacy"] and not with_legacy):
            continue
        others: dict = {}
        for e, x in sorted(by_bk[b["bk"]].items()):
            f = firm_of(e, firm_keys)
            if f != firm:
                others.setdefault(f, x["pos"])
        if len(others) < MIN_MANAGERS - 1:
            continue
        own.append(b["pos"] == "FOR")
        for f, pos in others.items():
            peers[f].append(pos == "FOR")
        pids.append(b["pid"])
    n = len(own)
    return {"n": n, "rate": sum(own) / n if n else None, "peers": dict(peers), "pids": pids,
            "n_legacy": sum(1 for b in mine if b["legacy"] and start <= b["date"] < end)}


def _peer_change(before: dict, after: dict):
    """(median change in pp, n_peers, median rate before, median rate after) over the peers
    that voted >= S1_PEER_MIN ballots in BOTH windows, each peer's own after-minus-before on
    the same ballots as the entity; None when fewer than MIN_PEERS qualify."""
    pb, pa, ch = [], [], []
    for f, bv in before["peers"].items():
        av = after["peers"].get(f, [])
        if len(bv) >= S1_PEER_MIN and len(av) >= S1_PEER_MIN:
            rb, ra = sum(bv) / len(bv), sum(av) / len(av)
            pb.append(rb)
            pa.append(ra)
            ch.append((ra - rb) * 100)
    if len(ch) < MIN_PEERS:
        return None
    return (statistics.median(ch), len(ch), statistics.median(pb), statistics.median(pa))


def _iso_add(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _is_hit(before: dict, after: dict) -> bool:
    if before["n"] < MIN_BALLOTS or after["n"] < MIN_BALLOTS:
        return False
    pc = _peer_change(before, after)
    if pc is None:
        return False
    change = (after["rate"] - before["rate"]) * 100
    return change <= -S1_MIN_MOVE_PP and change - pc[0] <= -S1_MIN_MOVE_PP


def s1_walk_back(eng: engine.Engine, year: int | None = None,
                 include_ambiguous: bool = False) -> dict:
    stats = {"collapsed": 0, "mixed": 0, "catch": set(), "amb": set()}
    firm_keys = _firm_keys(eng)
    themes: dict = {}
    out, n_pairs, n_gap, n_unpaired, n_reflow = [], 0, 0, 0, 0
    vers: dict = defaultdict(list)
    for r in eng.db.execute("SELECT * FROM policy_versions WHERE n_sentences >= ? "
                            "ORDER BY institution_id, doc_label, captured, commitment_id",
                            (engine.READABLE_MIN,)):
        vers[(r["institution_id"], r["doc_label"])].append(dict(r))
    multi = {}
    for (iid, _label), vs in sorted(vers.items()):
        for i in range(len(vs) - 1):
            a, b = vs[i], vs[i + 1]
            if a["adviser"] != b["adviser"]:
                n_unpaired += 1
                continue
            multi.setdefault(iid, eng.advisers_of(iid)["multi"])
            if multi[iid] and (b["adviser"] is None or b["adviser"] in CATCH_ALL):
                n_unpaired += 1
                continue
            sc = b["adviser"] if multi[iid] else None
            n_pairs += 1
            if year and int(b["captured"][:4]) != year:
                continue
            d = eng.policy_diff(iid, a["commitment_id"], b["commitment_id"])["result"]
            added = [t.lower() for t in d["added"]]
            for theme in S2_FTS:
                rx = re.compile("|".join(POLICY_THEMES[theme]["commitment"]), re.IGNORECASE)
                removed = []
                for t in d["removed"]:
                    if not rx.search(t):
                        continue
                    low = t.lower()
                    if any(difflib.SequenceMatcher(None, low, x).ratio() >= S1_REFLOW
                           for x in added):
                        n_reflow += 1
                    else:
                        removed.append(t)
                if not removed:
                    continue
                days = (date.fromisoformat(b["captured"])
                        - date.fromisoformat(a["captured"])).days
                if days > engine.GAP_DAYS:
                    n_gap += 1
                    continue
                if theme not in themes:
                    themes[theme] = _theme_ballots(eng, theme, include_ambiguous, stats)
                by_bk = themes[theme]
                mine = {}
                for bk, ents in by_bk.items():
                    for e in sorted(ents):
                        x = ents[e]
                        if x["inst"] == iid and (sc is None or x["adv"] == sc):
                            mine.setdefault(bk, x)
                mine = sorted(mine.values(), key=lambda x: (x["date"], x["pid"]))
                if not mine:
                    continue
                firm = firm_of(mine[0]["ent"], firm_keys)
                nxt = [x["captured"] for x in vs[i + 2:]]
                a_end = min([_iso_add(b["captured"], S1_WINDOW_DAYS), *nxt[:1]])
                b_start = max(a["captured"], _iso_add(b["captured"], -S1_WINDOW_DAYS))
                bef = _side(mine, by_bk, firm, firm_keys, b_start, b["captured"], True)
                aft = _side(mine, by_bk, firm, firm_keys, b["captured"], a_end, True)
                if not _is_hit(bef, aft):
                    continue
                bx = _side(mine, by_bk, firm, firm_keys, b_start, b["captured"], False)
                ax = _side(mine, by_bk, firm, firm_keys, b["captured"], a_end, False)
                change = (aft["rate"] - bef["rate"]) * 100
                peer_change, n_peers, peer_b, peer_a = _peer_change(bef, aft)
                gap = change - peer_change
                n_min = min(bef["n"], aft["n"])
                ent = mine[0]["ent"]
                out.append({
                    "screen": "S1", "entity": ent, "theme": theme, "year": b["captured"],
                    "doc_label": a["doc_label"],
                    "from_version": a["commitment_id"], "to_version": b["commitment_id"],
                    "from_captured": a["captured"], "to_captured": b["captured"],
                    "removed": removed, "n_removed": len(removed),
                    "removed_context": [_snippet(rx, t) for t in removed],
                    "window_before": [b_start, b["captured"]], "window_after": [b["captured"], a_end],
                    "n_before": bef["n"], "n_after": aft["n"],
                    "rate_before": round(bef["rate"], 4), "rate_after": round(aft["rate"], 4),
                    "n_peers": n_peers,
                    "peer_before": round(peer_b, 4), "peer_after": round(peer_a, 4),
                    "change_pp": round(change, 2), "peer_change_pp": round(peer_change, 2),
                    "gap_pp": round(gap, 2), "n_ballots": n_min,
                    "entity_rate": round(aft["rate"], 4), "peer_median": round(peer_a, 4),
                    "score": round(-gap * math.sqrt(n_min), 2),
                    "includes_legacy": bool(bef["n_legacy"] or aft["n_legacy"]),
                    "n_legacy_ballots": bef["n_legacy"] + aft["n_legacy"],
                    "n_before_ex_legacy": bx["n"], "n_after_ex_legacy": ax["n"],
                    "holds_without_legacy": _is_hit(bx, ax),
                    "example_proposal_ids": sorted(aft["pids"])[:3],
                    "reproduce": [
                        f"glasshouse ask policy_diff institution={iid} "
                        f"from_id={a['commitment_id']} to_id={b['commitment_id']}",
                        f"glasshouse ask peers theme={theme} since={b_start} until={a_end} "
                        f"min_managers={MIN_MANAGERS} institution={iid}"
                        + (f" adviser={sc}" if sc else "")]})
    out.sort(key=lambda c: (-c["score"], c["entity"], c["theme"], c["to_version"]))
    return {"screen": "S1", "year": year, "candidates": out, "matched_funds": [],
            "n_tested": n_pairs * len(POLICY_THEMES), "n_version_pairs": n_pairs, "n_archive_gap_excluded": n_gap,
            "n_unpaired_skipped": n_unpaired, "n_reflowed_not_removed": n_reflow,
            "excluded_catch_all": len(stats["catch"]),
            "excluded_catch_all_entities": len(stats.get("catch_ents", ())),
            "n_ambiguous_excluded": len(stats["amb"]),
            "share_class_rows_collapsed": stats["collapsed"], "mixed": stats["mixed"]}


# ------------------------------------------------------------------------- S4

S4_MIN_MOVE_PP = 25.0
S4_MIN_GAP_PP = 15.0
S4_NOTE = ("The support rate moved between these two proxy seasons, by more than the same "
           "ballots moved at peer firms, and no policy version of this adviser was captured or "
           "authored between the seasons' midpoints. This states no cause; the record does not "
           "say why the rate moved.")


def season_of(day: str | None) -> int | None:
    """Proxy season of an ISO date: July-June, named for the year it ends (2023-07-01 is 2024);
    None for a date that is not ISO."""
    if not day or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    return int(day[:4]) + (1 if int(day[5:7]) >= 7 else 0)


def _season_bounds(season: int) -> tuple[str, str]:
    """[start, end) ISO dates of a season."""
    return f"{season - 1}-07-01", f"{season}-07-01"


def _season_mid(season: int) -> str:
    a, b = (date.fromisoformat(x) for x in _season_bounds(season))
    return (a + (b - a) / 2).isoformat()


def _s4_hit(a: dict, b: dict) -> tuple | None:
    """(change_pp, peer move, n_peers, gap) when the move is a hit on the figures, else None."""
    if a["n"] < MIN_BALLOTS or b["n"] < MIN_BALLOTS:
        return None
    pc = _peer_change(a, b)
    if pc is None:
        return None
    change = (b["rate"] - a["rate"]) * 100
    sign = 1 if change > 0 else -1
    if abs(change) < S4_MIN_MOVE_PP or sign * (change - pc[0]) < S4_MIN_GAP_PP:
        return None
    return change, pc[0], pc[1], change - pc[0]


def _entity_versions(eng: engine.Engine, ent: str, cache: dict) -> list:
    """Readable policy versions of the entity's adviser (every document of the institution
    when it has one adviser), by capture date."""
    inst, adv = _split_entity(ent)
    if inst not in cache:
        cache[inst] = (
            [dict(r) for r in eng.db.execute(
                "SELECT * FROM policy_versions WHERE institution_id = ? AND n_sentences >= ? "
                "ORDER BY captured, commitment_id", (inst, engine.READABLE_MIN))],
            eng.advisers_of(inst)["multi"])
    vs, multi = cache[inst]
    return [v for v in vs if v["adviser"] == adv] if multi else vs


def _s4_coverage(vs: list, a_mid: str, b_mid: str) -> tuple[list, str]:
    """(versions captured or authored in (a_mid, b_mid], 'ok' | 'gap'). With none in range the
    archive must have a capture at or before a_mid and one at or after b_mid, no further
    apart than engine.GAP_DAYS; otherwise the text in force is unknown: 'gap'."""
    inr = [{"commitment_id": v["commitment_id"], "captured": v["captured"],
            "authored": v["authored"]} for v in vs
           if any(d and a_mid < d <= b_mid for d in (v["captured"], v["authored"]))]
    if inr:
        return inr, "ok"
    before = [v["captured"] for v in vs if v["captured"] <= a_mid]
    after = [v["captured"] for v in vs if v["captured"] >= b_mid]
    if not before or not after:
        return [], "gap"
    span = (date.fromisoformat(min(after)) - date.fromisoformat(max(before))).days
    return [], "ok" if span <= engine.GAP_DAYS else "gap"


def s4_unexplained_shift(eng: engine.Engine, year: int | None = None,
                         include_ambiguous: bool = False) -> dict:
    """`year` keeps pairs whose later season is that year."""
    stats = {"collapsed": 0, "mixed": 0, "catch": set(), "amb": set()}
    firm_keys = _firm_keys(eng)
    vcache: dict = {}
    out, gaps, rows = [], [], []
    n_pairs = n_explained = n_bad_date = 0
    for theme in engine.THEMES:
        by_bk = _theme_ballots(eng, theme, include_ambiguous, stats)
        by_ent: dict = defaultdict(lambda: defaultdict(list))
        for ents in by_bk.values():
            for e, x in ents.items():
                sn = season_of(x["date"])
                if sn is None:
                    n_bad_date += 1
                else:
                    by_ent[e][sn].append(x)
        for ent in sorted(by_ent):
            seasons = by_ent[ent]
            firm = firm_of(ent, firm_keys)
            sides: dict = {}

            def side(sn, legacy=True, *, seasons=seasons, sides=sides, firm=firm, by_bk=by_bk):
                k = (sn, legacy)
                if k not in sides:
                    lo, hi = _season_bounds(sn)
                    mine = sorted(seasons[sn], key=lambda v: (v["date"], v["pid"]))
                    sides[k] = _side(mine, by_bk, firm, firm_keys, lo, hi, legacy)
                return sides[k]
            for sa in sorted(seasons):
                sb = sa + 1
                if sb not in seasons or (year and sb != year):
                    continue
                if len(seasons[sa]) < MIN_BALLOTS or len(seasons[sb]) < MIN_BALLOTS:
                    continue
                n_pairs += 1
                a, b = side(sa), side(sb)
                hit = _s4_hit(a, b)
                if not hit:
                    continue
                change, peer_move, n_peers, gap = hit
                inr, cov = _s4_coverage(_entity_versions(eng, ent, vcache),
                                        _season_mid(sa), _season_mid(sb))
                n_min = min(a["n"], b["n"])
                row = {
                    "screen": "S4", "entity": ent, "theme": theme,
                    "season_a": sa, "season_b": sb, "year": sb,
                    "n_a": a["n"], "rate_a": round(a["rate"], 4),
                    "n_b": b["n"], "rate_b": round(b["rate"], 4),
                    "change_pp": round(change, 2), "peer_median_move_pp": round(peer_move, 2),
                    "n_peers": n_peers, "gap_pp": round(gap, 2),
                    "n_ballots": n_min, "entity_rate": round(b["rate"], 4),
                    "peer_median": round(b["rate"] - (change - peer_move) / 100, 4),
                    "score": round(abs(gap) * math.sqrt(n_min), 2),
                    "policy_versions_in_range": inr,
                    "policy_coverage": "gap" if cov == "gap" else "ok",
                    "window_a": list(_season_bounds(sa)), "window_b": list(_season_bounds(sb)),
                    "midpoints": [_season_mid(sa), _season_mid(sb)],
                    "includes_legacy": bool(a["n_legacy"] or b["n_legacy"]),
                    "n_legacy_ballots": a["n_legacy"] + b["n_legacy"],
                    "holds_without_legacy": _s4_hit(side(sa, False), side(sb, False)) is not None,
                    "example_proposal_ids": sorted(b["pids"])[:3], "note": S4_NOTE,
                    "reproduce": [_reproduce_peers(ent, theme, sb)]}
                row["_state"] = "explained" if inr else cov
                rows.append(row)
    # one adviser filed under two institutions is one entity: its policy is explained if any
    # filing's is, an archive gap if any filing has one, else unexplained
    for g in _firm_groups(rows, firm_keys, ("season_a", "season_b")):
        states = {r["_state"] for r in g}
        pool = max(g, key=lambda c: (c["n_ballots"], c["score"], c["entity"]))
        if "explained" in states:
            n_explained += 1
            continue
        _merged(pool, g)
        pool["policy_coverage"] = "gap" if "gap" in states else "ok"
        (gaps if "gap" in states else out).append(pool)
    for r in out + gaps:
        r.pop("_state", None)
    out.sort(key=lambda c: (-c["score"], c["entity"], c["theme"], c["season_b"]))
    gaps.sort(key=lambda c: (-c["score"], c["entity"], c["theme"], c["season_b"]))
    return {"screen": "S4", "year": year, "candidates": out, "matched_funds": [],
            "archive_gap": gaps, "n_archive_gap": len(gaps), "n_season_pairs": n_pairs, "n_tested": n_pairs,
            "n_policy_version_in_range": n_explained, "n_non_iso_date_ballots": n_bad_date,
            "excluded_catch_all": len(stats["catch"]),
            "excluded_catch_all_entities": len(stats.get("catch_ents", ())),
            "n_ambiguous_excluded": len(stats["amb"]),
            "share_class_rows_collapsed": stats["collapsed"], "mixed": stats["mixed"]}


# ------------------------------------------------------------------------- S6

S6_INDEX = re.compile(r"\b(?:index|idx|s&p|russell|msci|ftse|nasdaq|total\s+(?:stock\s+)?market"
                      r"|dow\s+jones)\b", re.IGNORECASE)


def _legacy_heading_names(eng: engine.Engine) -> dict[str, str]:
    """series_id -> fund heading printed in a legacy N-PX and mapped to that series by the SEC
    series dataset (`legacy_parse.series_fallback`), for series no filing names. Display only:
    it never feeds the fund-class logic. The most-used heading wins; rows mapped by the
    single-fund rule carry no series id and are skipped."""
    best: dict[str, tuple] = {}
    try:
        rows = eng.ledger.execute("SELECT series_fallback FROM legacy_parse "
                                  "WHERE series_fallback IS NOT NULL AND series_fallback != ''")
    except Exception:
        return {}
    for r in rows:
        try:
            items = ast.literal_eval(r[0])
        except (ValueError, SyntaxError):
            continue
        for h, sid, n in items:
            if sid and h and (sid not in best or (n, h) > best[sid]):
                best[sid] = (n, h)
    return {sid: h for sid, (_, h) in best.items()}


def series_label(x: dict) -> str:
    """`S000123 Fund Name`; a name from a legacy heading says so; `unknown` when none."""
    if x.get("name"):
        return f"{x['series_id']} {x['name']}"
    if x.get("name_fallback"):
        return f"{x['series_id']} {x['name_fallback']} (legacy heading)"
    return f"{x['series_id']} unknown"


def _series_side(ids: set, names: dict, fallback: dict | None = None) -> list:
    out = []
    for s in sorted(ids):
        nm = (names.get(s) or (None,))[0]
        out.append({"series_id": s, "name": nm,
                    "name_fallback": None if nm else (fallback or {}).get(s)})
    return out


S6_ESG = re.compile(r"\b(?:SRI|World\s+Selection|Fossil\w*|Carbon|Ethical)\b",
                    re.IGNORECASE)
S6_CAVEAT = ("Pass-through and client-directed voting are not marked in the data and cannot be "
             "ruled out: a split may reflect clients instructing their own votes.")


def fund_class(name: str | None) -> str:
    """By name only (the data carries no fund type): esg_index, index, esg_active, active,
    unknown (no name)."""
    if not name:
        return "unknown"
    idx = bool(S6_INDEX.search(name))
    esg = esg_name(name) or bool(S6_ESG.search(name))
    return ("esg_index" if esg else "index") if idx else ("esg_active" if esg else "active")


def _class_mix(side: list) -> dict:
    mix: dict = defaultdict(int)
    for x in side:
        mix[fund_class(x["name"])] += 1
    return dict(sorted(mix.items()))


def _set_aside_reason(fs: list, as_: list) -> str | None:
    """'fund_type': every FOR series one class, every AGAINST series another. 'esg_funds_only':
    the disagreement vanishes once ESG-labelled series are removed (S5's territory). Unknown
    names never explain a split."""
    fc = {fund_class(x["name"]) for x in fs}
    ac = {fund_class(x["name"]) for x in as_}
    if len(fc) == 1 and len(ac) == 1 and fc != ac and "unknown" not in fc | ac:
        return "fund_type"
    esg = {"esg_index", "esg_active"}
    rest_f = [x for x in fs if fund_class(x["name"]) not in esg]
    rest_a = [x for x in as_ if fund_class(x["name"]) not in esg]
    if (len(rest_f) < len(fs) or len(rest_a) < len(as_)) and not (rest_f and rest_a):
        return "esg_funds_only"
    return None


def _merge_mix(mixes) -> dict:
    """Total series-sides per class across a candidate's split ballots."""
    tot: dict = defaultdict(int)
    for m in mixes:
        for k, v in m.items():
            tot[k] += v
    return dict(sorted(tot.items()))


S6_PATTERN_RANK = {"team_split": 0, "mixed": 1, "outlier_fund": 2}
LONE_SHARE = 0.60
MIN_PATTERN_BALLOTS = 5
TEAM_SHARE = 0.50

DIVERGE_RX = (
    re.compile(r"\b(?:may|can|might|could|will)\s+(?:\w+\s+){0,3}?vote\s+(?:the\s+same\s+\w+\s+)?"
               r"differently\b", re.IGNORECASE),
    re.compile(r"\bdifferently\s+on\s+the\s+same\b", re.IGNORECASE),
    re.compile(r"\bdifferent\s+portfolio\s+managers?\b", re.IGNORECASE),
    re.compile(r"\bnot\s+required\s+to\s+vote\s+(?:consistently|uniformly|the\s+same)",
               re.IGNORECASE),
)


def divergence_clause(sentence: str | None) -> bool:
    """A policy sentence that lets portfolio managers or funds vote the same item
    differently. Needs a voting word as well, to keep 'different portfolio managers' out of
    unrelated sentences."""
    return bool(sentence and re.search(r"\bvot", sentence, re.IGNORECASE)
                and any(rx.search(sentence) for rx in DIVERGE_RX))


def policy_divergence(eng, institution: str, adviser: str | None) -> dict:
    """Latest archived policy sentence of this institution/adviser that allows divergent
    votes (read-only policy_search). No hit is not evidence the policy forbids it: the
    archive may be missing or reworded."""
    try:
        rows = eng.policy_search(
            "differently OR (portfolio AND managers AND vote) OR consistently",
            institution=institution, adviser=adviser, limit=400)["result"]
    except ValueError:
        rows = []
    hits = [r for r in rows if divergence_clause(r["text"])]
    if not hits:
        return {"policy_allows_divergence": False,
                "policy_note": "no divergence clause found in the archived policy text; "
                               "absence in the archive is not evidence the policy forbids it"}
    # a clause about funds of funds only is the weaker evidence: prefer any other
    h = max(hits, key=lambda r: (not re.search(r"funds?\s+of\s+funds", r["text"], re.I),
                                 r["captured"] or "", r["commitment_id"]))
    return {"policy_allows_divergence": True, "policy_sentence": h["text"],
            "policy_version_id": h["commitment_id"], "policy_captured": h["captured"],
            "policy_url": h.get("url")}


def _s6_pattern(split: list) -> tuple[str, dict | None, list]:
    """Which series drive a candidate's split ballots (all non-legacy). A series is `lone`
    on a ballot when it is the only one on its side and the other side has >= 2."""
    n = len(split)
    st: dict = defaultdict(lambda: {"for": 0, "against": 0, "lone": 0, "lone_for": 0,
                                    "lone_against": 0, "sib_for": 0, "sib_n": 0})
    for e in split:
        fs, as_ = [x["series_id"] for x in e["for"]], [x["series_id"] for x in e["against"]]
        for side, mine, other in (("for", fs, as_), ("against", as_, fs)):
            for sid in mine:
                st[sid][side] += 1
                if len(mine) == 1 and len(other) >= 2:
                    st[sid]["lone"] += 1
                    st[sid]["lone_" + side] += 1
        for sid in fs + as_:
            sib = [x for x in fs + as_ if x != sid]
            st[sid]["sib_n"] += len(sib)
            st[sid]["sib_for"] += sum(1 for x in sib if x in fs)
    rows = []
    for sid, v in st.items():
        k = v["for"] + v["against"]
        rows.append({"series_id": sid, "for": v["for"], "against": v["against"],
                     "for_rate": round(v["for"] / k, 4),
                     "siblings_for_rate": round(v["sib_for"] / v["sib_n"], 4)
                     if v["sib_n"] else None,
                     "lone_share": round(v["lone"] / n, 4),
                     "lone_side": ("FOR" if v["lone_for"] >= v["lone_against"] else "AGAINST")
                     if v["lone"] else None})
    rows.sort(key=lambda r: (-r["lone_share"], -(r["for"] + r["against"]), r["series_id"]))
    top = rows[0] if rows else None
    if n < MIN_PATTERN_BALLOTS:      # recurrence on a handful of ballots proves nothing
        return "mixed", None, rows
    if top and top["lone_share"] >= LONE_SHARE:
        return "outlier_fund", top, rows
    recur_f = sum(1 for v in st.values() if v["for"] / n >= TEAM_SHARE)
    recur_a = sum(1 for v in st.values() if v["against"] / n >= TEAM_SHARE)
    return ("team_split" if recur_f >= 2 and recur_a >= 2 else "mixed"), None, rows


def s6_internal_split(eng: engine.Engine, year: int | None = None,
                      include_ambiguous: bool = False) -> dict:
    """Ballots where one entity's fund series voted opposite ways. Direction of the proposal
    does not matter for a split, so ambiguous-polarity wordings are kept (the flag is accepted
    for CLI symmetry). The data marks neither pass-through nor client-directed voting, so
    those cannot be ruled out here; a series whose own lines disagree (split within one fund
    or across share classes) is left out of both sides and counted. Counts come from
    `Engine.split_scan`, the scan behind the `fund_split` tool. The headline `n_ballots` /
    `n_split` and the 30-ballot floor exclude legacy rows; `with_legacy_*` include them."""
    names = eng.series_names()
    fallback = _legacy_heading_names(eng)
    out, benign_ex = [], []
    aside = {"fund_type": 0, "esg_funds_only": 0}
    n_benign = n_within = n_catch = collapsed = mixed = n_dupe = 0
    policy_cache: dict = {}
    for theme in engine.THEMES:
        scan = eng.split_scan(theme, year=year, skip_entity=is_catch_all)
        collapsed += scan["collapsed"]
        mixed += scan["mixed"]
        n_catch += scan["n_catch"]
        n_dupe += scan["n_dupe"]
        stat: dict = defaultdict(lambda: {"n": 0, "split": [], "benign": 0, "within": 0,
                                          "legacy": 0, "n_all": 0, "split_all": 0})
        for b in scan["ballots"]:
            r, ent = b["row"], b["ent"]
            st = stat[ent]
            n_within += bool(b["within"])
            st["n_all"] += 1
            st["legacy"] += b["legacy"]
            if b["f_ids"] and b["a_ids"]:
                st["split_all"] += 1
            if b["legacy"]:
                continue
            st["n"] += 1
            st["within"] += bool(b["within"])
            if b["f_ids"] and b["a_ids"]:
                fs = _series_side(b["f_ids"], names, fallback)
                as_ = _series_side(b["a_ids"], names, fallback)
                ex = {"proposal_id": r["proposal_id"], "ballot_key": r["ballot_key"],
                      "issuer_name": r["issuer_name"], "meeting_date": r["meeting_date"],
                      "for": fs, "against": as_, "legacy": False}
                reason = _set_aside_reason(fs, as_)
                if reason:
                    st["benign"] += 1
                    n_benign += 1
                    aside[reason] += 1
                    if len(benign_ex) < 5:
                        benign_ex.append(ex | {"entity": ent, "theme": theme, "reason": reason})
                else:
                    st["split"].append(ex | {"class_mix": {"for": _class_mix(fs),
                                                           "against": _class_mix(as_)}})
        for ent, st in stat.items():
            n, sp = st["n"], st["split"]
            if n < MIN_BALLOTS or not sp:
                continue
            share = len(sp) / n
            ex3 = sorted(sp, key=lambda e: (-(len(e["for"]) + len(e["against"])),
                                            e["proposal_id"]))[:3]
            pattern, drv, frows = _s6_pattern(sp)
            for fr in frows:
                fr["name"] = (names.get(fr["series_id"]) or (None,))[0]
                fr["name_fallback"] = None if fr["name"] else fallback.get(fr["series_id"])
            driver = None if drv is None else {
                "series_id": drv["series_id"], "name": drv["name"],
                "name_fallback": drv["name_fallback"],
                "side": drv["lone_side"], "lone_share": drv["lone_share"]}
            inst, adv = _split_entity(ent)
            if ent not in policy_cache:
                policy_cache[ent] = policy_divergence(eng, inst, adv)
            out.append({
                "screen": "S6", "entity": ent, "theme": theme, "year": year or "all",
                "n_ballots": n, "n_split": len(sp), "split_share": round(share, 4),
                "with_legacy_ballots": st["n_all"], "with_legacy_split": st["split_all"],
                "pattern": pattern, "driver": driver, "series_rates": frows[:8],
                "n_benign_index_vs_active": st["benign"],
                "n_ballots_with_within_series_disagreement": st["within"],
                "entity_rate": round(share, 4), "peer_median": 0.0, "n_peers": 0,
                "gap_pp": round(share * 100, 2), "score": round(share * 100, 2),
                "includes_legacy": False, "n_legacy_ballots": st["legacy"],
                "holds_without_legacy": True,
                **policy_cache[ent],
                "class_mix": {k: _merge_mix(e["class_mix"][k] for e in sp)
                              for k in ("for", "against")},
                "caveat": S6_CAVEAT,
                "examples": ex3, "example_proposal_ids": [e["proposal_id"] for e in ex3],
                "reproduce": [f"glasshouse ask fund_split institution={inst} theme={theme}"
                              + (f" adviser={adv}" if adv else ""),
                              *[f"glasshouse ask fund_votes proposal_id={e['proposal_id']}"
                                for e in ex3]]})
    firm_keys = _firm_keys(eng)
    out = [_merged(max(g, key=lambda c: (c["n_ballots"], c["split_share"], c["entity"])), g)
           for g in _firm_groups(out, firm_keys)]
    out.sort(key=lambda c: (S6_PATTERN_RANK[c["pattern"]], -c["split_share"], -c["n_ballots"],
                            c["entity"], c["theme"]))
    return {"screen": "S6", "year": year, "candidates": out, "matched_funds": [],
            "n_benign_index_vs_active": n_benign, "n_set_aside": aside,
            "caveat": S6_CAVEAT, "benign_examples": benign_ex,
            "n_within_series_disagreement": n_within, "n_duplicate_items": n_dupe,
            "excluded_catch_all": n_catch, "excluded_catch_all_entities": None,
            "n_ambiguous_excluded": 0,
            "share_class_rows_collapsed": collapsed, "mixed": mixed}


# ------------------------------------------------------------------------- run

SCREENS = {"S3": s3_peer_outliers, "S5": s5_esg_funds, "S2": s2_say_vs_do,
           "S1": s1_walk_back, "S4": s4_unexplained_shift, "S6": s6_internal_split}


SERIES = 3


def chance(c: dict, n_tested: int) -> float | None:
    """Expected number of candidates this strong if nobody differed from their peers. Rough,
    and on the careful side: proposals come in series (one request sent to many companies is
    one decision, not twenty), so SERIES ballots count as one independent decision."""
    def var(rate: float, n: int) -> float:
        n = max(n / SERIES, 1)
        p = (rate * n + 1) / (n + 2)               # never 0: two extreme rates can be luck too
        return p * (1 - p) / n
    if c["screen"] == "S6":
        return None                                # a count of split items, not a comparison
    if c["screen"] in ("S1", "S4"):
        a, b = ("before", "after") if c["screen"] == "S1" else ("a", "b")
        v = var(c[f"rate_{a}"], c[f"n_{a}"]) + var(c[f"rate_{b}"], c[f"n_{b}"])
    else:
        n = c.get("n_shared", c["n_ballots"])
        # the peers' median varies too
        v = var(c["peer_median"], n) + var(c.get("entity_rate_shared", c["entity_rate"]), n)
    tail = math.erfc(abs(c["gap_pp"]) / 100 / math.sqrt(2 * v))
    return min(1.0, tail * max(n_tested, 1))


def run(eng: engine.Engine, which: str = "all", year: int | None = None,
        include_ambiguous: bool = False) -> dict:
    names = list(SCREENS) if which.lower() == "all" else [which.upper()]
    bad = [n for n in names if n not in SCREENS]
    if bad:
        raise ValueError(f"unknown screen {which!r}; known: {', '.join(SCREENS)}, all")
    res = {}
    for n in names:
        r = SCREENS[n](eng, year=year, include_ambiguous=include_ambiguous)
        r["n_candidates"] = len(r["candidates"])
        for c in r["candidates"]:
            c["chance"] = chance(c, r.get("n_tested", 0))
        res[n] = r
    return res


def _ent_label(c: dict) -> str:
    """The entity, or `a+b` when one adviser was filed under several institutions."""
    return "+".join(c["entities"]) if len(c.get("entities", ())) > 1 else c["entity"]


def _render_s4(r: dict, shown: list) -> list[str]:
    lines = [f"{r['n_season_pairs']} consecutive-season pairs checked; "
             f"{r['n_policy_version_in_range']} shifts had a policy version in range (not "
             f"unexplained); {r['n_archive_gap']} shifts sit in an archive gap "
             f"(policy_coverage: gap, not called unexplained)",
             f"{'score':>8} {'entity':<24} {'theme':<14} {'seasons':<10} {'a':>13} {'b':>13} "
             f"{'peer mv':>8} {'np':>3} {'gap_pp':>7} {'cov':>4} {'leg':>4} {'w/o':>5}"]
    for c in shown:
        lines.append(f"{c['score']:>8.1f} {_ent_label(c)[:24]:<24} {c['theme'][:14]:<14} "
                     f"{c['season_a']}>{c['season_b']:<5} {c['rate_a']:>6.3f} n={c['n_a']:<4} "
                     f"{c['rate_b']:>6.3f} n={c['n_b']:<4} {c['peer_median_move_pp']:>8.1f} "
                     f"{c['n_peers']:>3} {c['gap_pp']:>7.1f} {c['policy_coverage']:>4} "
                     f"{c['n_legacy_ballots']:>4} {str(c['holds_without_legacy']):>5}")
        lines.append(f"{'':>8} policy versions in range: {c['policy_versions_in_range'] or 'none'}"
                     f"  {c['reproduce'][0]}")
    return lines


def _render_s6(r: dict, shown: list) -> list[str]:
    sa = r.get("n_set_aside", {})
    lines = [f"{r['n_benign_index_vs_active']} split ballots set aside by fund name "
             f"({sa.get('fund_type', 0)} fund-type-explained, {sa.get('esg_funds_only', 0)} "
             f"ESG funds alone differ: S5's territory); {r['n_within_series_disagreement']} "
             f"ballots had a series disagreeing with itself (left out of both sides)",
             "CAVEAT: " + r.get("caveat", S6_CAVEAT),
             f"{'share':>6} {'entity':<24} {'theme':<14} {'n':>5} {'split':>6} {'benign':>6} "
             f"{'w/leg n':>8} {'w/leg s':>8} {'pattern':<12} policy"]
    for c in shown:
        lines.append(f"{c['split_share']:>6.3f} {_ent_label(c)[:24]:<24} {c['theme'][:14]:<14} "
                     f"{c['n_ballots']:>5} {c['n_split']:>6} {c['n_benign_index_vs_active']:>6} "
                     f"{c['with_legacy_ballots']:>8} {c['with_legacy_split']:>8} "
                     f"{c['pattern']:<12} {'allows' if c['policy_allows_divergence'] else '-'}")
        d = c["driver"]
        if d:
            lines.append(f"{'':>6} driver {series_label(d)}: lone {d['side']} on "
                         f"{d['lone_share']:.0%} of split ballots")
        if c["policy_allows_divergence"]:
            lines.append(f"{'':>6} policy v{c['policy_version_id']} ({c['policy_captured']}): "
                         f"\"{c['policy_sentence'][:160]}\"")
        lines.append(f"{'':>6} class mix FOR {c['class_mix']['for']} | AGAINST "
                     f"{c['class_mix']['against']}  [{S6_CAVEAT}]")
        for e in c["examples"]:
            lines.append(f"{'':>6} {e['proposal_id']}: FOR "
                         f"{'; '.join(series_label(s) for s in e['for'][:3])} | AGAINST "
                         f"{'; '.join(series_label(s) for s in e['against'][:3])}")
    return lines


def _render_policy(n: str, r: dict, shown: list) -> list[str]:
    lines = []
    if n == "S2":
        lines.append(f"{r['n_stance_versions']} policy versions state support for a theme; "
                     f"{r['n_archive_gap_excluded']} dropped for an archive gap, "
                     f"{r['n_unpaired_skipped']} adviser-unpaired skipped")
        lines.append(f"{'score':>8} {'entity':<24} {'theme':<14} {'ver':>7} {'in force':<23} "
                     f"{'n':>4} {'FOR':>4} {'AGN':>4} {'MIX':>4} {'rate':>6} {'leg':>4} {'w/o':>5}")
        for c in shown:
            lines.append(f"{c['score']:>8.1f} {c['entity'][:24]:<24} {c['theme'][:14]:<14} "
                         f"{c['version_id']:>7} {c['year']:<23} {c['n_ballots']:>4} {c['for']:>4} "
                         f"{c['against']:>4} {c['mixed']:>4} {c['entity_rate']:>6.3f} "
                         f"{c['n_legacy_ballots']:>4} {str(c['holds_without_legacy']):>5}")
            lines.append(f"{'':>8} said: {c['said_context'][0]}")
            lines.append(f"{'':>8} ids {c['example_proposal_ids']}  {c['reproduce'][0]}")
        return lines
    lines.append(f"{r['n_version_pairs']} consecutive version pairs; "
                 f"{r['n_archive_gap_excluded']} dropped for an archive gap, "
                 f"{r['n_reflowed_not_removed']} removed-looking sentences were reflows, "
                 f"{r['n_unpaired_skipped']} adviser-unpaired skipped")
    lines.append(f"{'score':>8} {'entity':<24} {'theme':<14} {'from>to':<15} {'changed':<10} "
                 f"{'before':>13} {'after':>13} {'peer chg':>8} {'gap_pp':>7} {'leg':>4} {'w/o':>5}")
    for c in shown:
        lines.append(f"{c['score']:>8.1f} {c['entity'][:24]:<24} {c['theme'][:14]:<14} "
                     f"{c['from_version']}>{c['to_version']:<8} {c['to_captured']:<10} "
                     f"{c['rate_before']:>6.3f} n={c['n_before']:<4} {c['rate_after']:>6.3f} "
                     f"n={c['n_after']:<4} {c['peer_change_pp']:>8.1f} {c['gap_pp']:>7.1f} "
                     f"{c['n_legacy_ballots']:>4} {str(c['holds_without_legacy']):>5}")
        for t in c["removed_context"][:2]:
            lines.append(f"{'':>8} removed: {t}")
        lines.append(f"{'':>8} {c['reproduce'][0]}")
    return lines


def render(res: dict, top: int | None = None) -> str:
    lines = []
    for n, r in res.items():
        shown = r["candidates"][:top] if top else r["candidates"]
        lines.append(f"== {n}: {r['n_candidates']} candidates (leads, not findings)"
                     f"{'; showing top ' + str(len(shown)) if shown else ''}")
        weak = [c for c in r["candidates"] if (c.get("chance") or 0) > CHANCE_LIMIT]
        if "n_tested" in r:
            lines.append(f"{r['n_tested']} comparisons made; {len(weak)} of the "
                         f"{r['n_candidates']} candidates may be chance (see each row)")
        for c in shown:
            if c in weak:
                lines.append(f"   may be chance: {_ent_label(c)} {c['theme']} {c['year']} "
                             f"(luck alone would show about {c['chance']:.2g} like it)")
        if r.get("summary"):
            lines.append(r["summary"])
        ne = r.get("excluded_catch_all_entities")
        lines.append(f"excluded: {r.get('excluded_catch_all', 0)} proposals"
                     + (f" of {ne} catch-all entities" if ne else "")
                     + f" (UNRESOLVED/EXTERNAL/unlabelled); {r.get('n_ambiguous_excluded', 0)} "
                     f"ambiguous-polarity proposals (--include-ambiguous keeps them)"
                     + (f"; {r['duplicate_firm_entities_dropped']} duplicate-firm entity-years"
                        if "duplicate_firm_entities_dropped" in r else "")
                     + f"; {r.get('share_class_rows_collapsed', 0)} share-class rows folded "
                       f"into their ballot, "
                     + (f"{r['mixed_series_ballots']} MIXED series-ballots left out "
                        "(one series' classes voted differently)" if "mixed_series_ballots" in r
                        else f"{r.get('mixed', 0)} MIXED ballots left out "
                             "(classes voted differently)")
                     + (f"; {len(r['low_match'])} rows under the {MIN_MATCH_RATE:.0%} "
                        f"match guard held out as low_match" if "low_match" in r else ""))
        if n in ("S1", "S2"):
            lines += _render_policy(n, r, shown)
            continue
        if n in ("S4", "S6"):
            lines += (_render_s4 if n == "S4" else _render_s6)(r, shown)
            continue
        lines.append(f"{'score':>8} {'entity':<28} {'theme':<16} {'year':<10} {'n':>5} "
                     f"{'rate':>6} {'peers':>6} {'gap_pp':>7} {'np':>3} {'legacy n':>9} "
                     f"{'holds w/o':>9}")
        for c in shown:
            ent = c["entity"] + (f" [{c['series_name']}]" if "series_name" in c else "")
            if c.get("label"):
                ent = f"{c['label']} {ent}"
            lines.append(f"{c['score']:>8.1f} {ent[:60]:<28} {c['theme'][:16]:<16} "
                         f"{str(c['year'])[:10]:<10} {c['n_ballots']:>5} {c['entity_rate']:>6.3f} "
                         f"{c['peer_median']:>6.3f} {c['gap_pp']:>7.1f} {c['n_peers']:>3} "
                         f"{c['n_legacy_ballots']:>9} {str(c['holds_without_legacy']):>9}")
            lines.append(f"{'':>8} ids {c['example_proposal_ids']}  {c['reproduce'][0]}")
        if r["matched_funds"]:
            lines.append(f"-- {n}: series names matched by the ESG regex "
                         f"({len(r['matched_funds'])}); check by eye:")
            lines += [f"   {m['institution']:<22} {m['series_id']:<12} {m['series_name']}"
                      for m in r["matched_funds"]]
    return "\n".join(lines)


# ------------------------------------------------------------------ snapshots and diff

SNAPSHOT_DIR = DATA_DIR / "screens"
RATE_TOL = 5e-4          # rates are stored to 4 decimals; a move this small is rounding

# Natural key of a candidate: stable across engine rebuilds (entity, theme and the screen's own
# identity such as version ids, seasons or the series), never a list position or a score.
_KEY_FIELDS = {
    "S1": ("entity", "theme", "from_version", "to_version"),
    "S2": ("entity", "theme", "version_id"),
    "S3": ("entity", "theme", "year"),
    "S4": ("entity", "theme", "season_a", "season_b"),
    "S5": ("kind", "entity", "series_id", "theme", "by_year", "year"),
    "S6": ("entity", "theme", "year"),
}
# What "changed" means per screen: the counts and rates the reader sees.
_CMP_N = {"S1": ("n_before", "n_after"), "S2": ("n_ballots",), "S3": ("n_ballots",),
          "S4": ("n_a", "n_b"), "S5": ("n_ballots",), "S6": ("n_ballots", "n_split")}
_CMP_RATE = {"S1": ("rate_before", "rate_after"), "S2": ("entity_rate",),
             "S3": ("entity_rate", "peer_median"), "S4": ("rate_a", "rate_b"),
             "S5": ("entity_rate", "peer_median"), "S6": ("split_share",)}


def candidate_key(c: dict) -> tuple:
    return (c["screen"], *(c.get(k) for k in _KEY_FIELDS[c["screen"]]))


def engine_built_at(eng: engine.Engine) -> str:
    row = eng.db.execute("SELECT value FROM meta WHERE key = 'built_at'").fetchone()
    return row[0] if row else "unknown"


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                             cwd=Path(__file__).resolve().parent, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def make_snapshot(res: dict, built_at: str, commit: str) -> dict:
    return {"engine_built_at": built_at, "git_commit": commit,
            "screens": {n: {"n_candidates": len(r["candidates"]), "candidates": r["candidates"]}
                        for n, r in res.items()}}


def save_snapshot(snap: dict, directory: Path = SNAPSHOT_DIR) -> Path:
    """`<engine build date>.json`; a second build the same day gets `-HHMMSS` appended, so
    no earlier snapshot is overwritten (the same build saved twice rewrites its own file)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    built = snap["engine_built_at"]
    path = directory / f"{built[:10]}.json"
    if path.exists() and json.loads(path.read_text()).get("engine_built_at") != built:
        path = directory / f"{built[:10]}-{re.sub(r'[^0-9]', '', built[11:19])}.json"
    path.write_text(json.dumps(snap, indent=1, ensure_ascii=False))
    return path


def list_snapshots(directory: Path = SNAPSHOT_DIR) -> list[Path]:
    return sorted(Path(directory).glob("*.json"), key=lambda p: p.stem)


def _moved(screen: str, a: dict, b: dict) -> bool:
    if any(a.get(k) != b.get(k) for k in _CMP_N[screen]):
        return True
    return any(abs((a.get(k) or 0) - (b.get(k) or 0)) > RATE_TOL for k in _CMP_RATE[screen])


def diff_snapshots(old: dict, new: dict) -> dict:
    """Per screen: candidates NEW since `old`, GONE from it, and CHANGED (same key, different
    n or a rate off by more than rounding). Only screens present in both are compared."""
    out = {}
    for n in new["screens"]:
        if n not in old["screens"]:
            continue
        o = {candidate_key(c): c for c in old["screens"][n]["candidates"]}
        w = {candidate_key(c): c for c in new["screens"][n]["candidates"]}
        keep = [*_CMP_N[n], *_CMP_RATE[n]]
        out[n] = {
            "new": [w[k] for k in w if k not in o],
            "gone": [o[k] for k in o if k not in w],
            "changed": [{"key": list(k), "entity": w[k]["entity"], "theme": w[k]["theme"],
                         "before": {f: o[k].get(f) for f in keep},
                         "after": {f: w[k].get(f) for f in keep}}
                        for k in w if k in o and _moved(n, o[k], w[k])]}
    return out


def render_diff(d: dict, old: dict | None = None, new: dict | None = None) -> str:
    lines = []
    if old and new:
        lines.append(f"{old['engine_built_at']} ({old['git_commit'][:8]}) -> "
                     f"{new['engine_built_at']} ({new['git_commit'][:8]})")
    for n, r in d.items():
        lines.append(f"== {n}: {len(r['new'])} NEW, {len(r['gone'])} GONE, "
                     f"{len(r['changed'])} CHANGED")
        for tag, items in (("NEW", r["new"]), ("GONE", r["gone"])):
            lines += [f"  {tag:<7} {_ent_label(c)} | {c['theme']} | "
                      f"{'/'.join(str(c.get(k)) for k in _KEY_FIELDS[n][2:] if k not in ('theme',))}"
                      for c in items]
        for c in r["changed"]:
            moves = ", ".join(f"{f} {c['before'][f]} -> {c['after'][f]}"
                              for f in c["before"] if c["before"][f] != c["after"][f])
            lines.append(f"  CHANGED {c['entity']} | {c['theme']} | {moves}")
    return "\n".join(lines)
