"""Glasshouse CLI.

    glasshouse init-db
    glasshouse ingest enforcement --source all|fed|epa_echo
    glasshouse ingest npx --institution blackrock [--max-filings N] [--max-tables N]
    glasshouse ingest npx --cik 1100663 [...]
    glasshouse integrity
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import ledger, registry


def _conn(create: bool = False):
    if not create and not ledger.DB_PATH.is_file():
        # A check run in the wrong folder used to create an empty ledger and report OK.
        raise SystemExit(f"no ledger at {ledger.DB_PATH.resolve()}: run this from the project "
                         "folder, or `glasshouse init-db` to start a new one")
    conn = ledger.connect()
    registry.sync_to_ledger(conn)
    return conn


def cmd_init_db(_args) -> int:
    conn = _conn(create=True)
    n = conn.execute("SELECT COUNT(*) FROM institutions").fetchone()[0]
    print(f"ledger ready at {ledger.DB_PATH} ({n} institutions registered)")
    return 0


def cmd_ingest_enforcement(args) -> int:
    from . import http
    from .ingest import epa_echo, fed
    conn = _conn()
    sources = {"fed": fed, "epa_echo": epa_echo}
    names = list(sources) if args.source == "all" else [args.source]
    for name in names:
        try:
            actions = sources[name].fetch()
            n = ledger.replace_enforcement_list(conn, sources[name].AGENCY, actions,
                                                *([sources[name].namesake] if name == "epa_echo" else []))
        except Exception as e:
            conn.rollback()
            ledger.record_ingest_run(conn, name, 0, 0, error=http.fault(e))
            raise
        ledger.record_ingest_run(conn, name, len(actions), n)
        print(f"  {name:<12} fetched {len(actions):>6}, inserted {n:>6} new")
    return 0


def cmd_ingest_npx(args) -> int:
    from .ingest import npx
    conn = _conn()
    targets: list[tuple[str, str | None]] = []
    reingest = {a.strip() for a in (args.reingest or "").split(",") if a.strip()}
    if reingest:
        if not args.reason:
            print("error: --reingest needs --reason (logged in ingest_runs)", file=sys.stderr)
            return 2
        rows = conn.execute(
            f"SELECT DISTINCT cik, institution_id FROM filings WHERE accession IN "
            f"({','.join('?' * len(reingest))})", sorted(reingest)).fetchall()
        known = {r[0] for r in conn.execute(
            f"SELECT accession FROM filings WHERE accession IN "
            f"({','.join('?' * len(reingest))})", sorted(reingest))}
        if known != reingest:
            print(f"error: not in ledger: {sorted(reingest - known)}", file=sys.stderr)
            return 2
        for cik, inst_id in rows:
            if not inst_id:
                inst_id = registry.institution_for_cik(cik)
                if not inst_id:
                    print(f"error: filing for CIK {cik} has no institution and the CIK is "
                          f"not registered to exactly one; fix config/institutions.yaml",
                          file=sys.stderr)
                    return 2
            stats = npx.ingest_npx(conn, cik, institution_id=inst_id, reingest=reingest,
                                   reingest_reason=args.reason,
                                   legacy_proxyedge=getattr(args, "legacy_proxyedge", False),
                                   legacy_iss_text=getattr(args, "legacy_iss", False),
                                   legacy_issueno_text=getattr(args, "legacy_issueno", False))
            print(f"  CIK {cik}: {stats}")
        return 0
    if args.cik:
        resolved = registry.institution_for_cik(args.cik)
        if args.institution and resolved and resolved != args.institution:
            print(f"error: CIK {args.cik} is registered to {resolved}, not "
                  f"{args.institution}", file=sys.stderr)
            return 2
        inst_id = args.institution or resolved
        if not inst_id:
            print(f"error: CIK {args.cik} is not registered to exactly one institution; "
                  f"pass --institution (never record an orphan filing)", file=sys.stderr)
            return 2
        targets.append((args.cik, inst_id))
    elif args.institution:
        for trust in registry.npx_ciks(args.institution):
            targets.append((trust["cik"], args.institution))
    else:
        print("error: provide --cik or --institution", file=sys.stderr)
        return 2
    for cik, inst_id in targets:
        stats = npx.ingest_npx(conn, cik, institution_id=inst_id,
                               max_filings=args.max_filings, max_tables=args.max_tables,
                               legacy=getattr(args, "legacy", False),
                               legacy_proxyedge=getattr(args, "legacy_proxyedge", False),
                               legacy_iss_text=getattr(args, "legacy_iss", False),
                               legacy_issueno_text=getattr(args, "legacy_issueno", False))
        print(f"  CIK {cik}: {stats}")
    return 0


def cmd_ingest_nport(args) -> int:
    from .ingest import nport
    conn = _conn()
    stats = nport.ingest_nport(conn, args.cik, institution_id=args.institution,
                               max_filings=args.max_filings)
    print(f"  {stats}")
    return 0


def cmd_release(args) -> int:
    from . import release
    conn = _conn()
    try:
        info = release.build_release(conn, version=args.version,
                                     with_parquet=not args.no_parquet,
                                     with_sqlite=args.with_sqlite,
                                     no_derived=args.no_derived)
    except release.StaleEngineError as exc:
        print(f"  release refused: {exc}")
        return 1
    print(f"  release v{info['version']} → {info['dir']}")
    print(f"  {info['file_count']} files · {info['bytes'] / 1e6:.1f} MB · "
          f"formats: {', '.join(info['formats'])}")
    for t, meta in info["tables"].items():
        if meta["rows"]:
            print(f"    {t:<22} {meta['rows']:>10,} rows")
    print("  verify:  cd " + info["dir"] + " && sha256sum -c MANIFEST.sha256")
    print("  publish: upload the vX directory to Zenodo/HF for a citable DOI.")
    if "parquet" not in info["formats"]:
        print("  (CSV only — `pip install glasshouse[release]` to also emit Parquet)")
    return 0


def cmd_restore(args) -> int:
    from . import restore
    try:
        info = restore.restore(args.bundle)
    except restore.RestoreError as exc:
        print(f"  restore refused: {exc}")
        return 1
    print(f"  restored bundle {info['version']} (MANIFEST.sha256 verified, "
          f"{info['manifest_sha256'][:12]}) → {info['ledger']} in {info['seconds']} s")
    for t, n in info["counts"].items():
        print(f"    {t:<22} {n:>10,} rows")
    print("  votes: the bundle holds only kept rows, so every restored vote has "
          "is_duplicate = 0 (as-filed duplicates and legacy rows are not in it).")
    print("  policy text is NOT in the bundle: commitments keep URLs, hashes and Wayback "
          "timestamps; re-fetch the wording with `glasshouse ingest commitments --wayback`.")
    print("  stamped in ingest_runs as 'restore:...': this is not a live ingest.")
    print("  next: glasshouse engine build")
    return 0


def cmd_ingest_commitments(args) -> int:
    from .ingest import commitments
    conn = _conn()
    if args.purge_errors:
        n = commitments.purge_error_pages(conn)
        print(f"  purged {n} error-page or truncated-PDF rows masquerading as policy versions")
        commitments.backfill_text_hashes(conn)   # also re-reads placeholder PDF dates
        n = commitments.backfill_identity_hashes(conn)
        print(f"  identity hashes recomputed for {n} rows")
        return 0
    insts = registry.load()
    new = commitments.fetch_live(conn, insts)
    from .ingest import sai_appendix
    new.update(sai_appendix.fetch_sai_appendices(conn, insts))
    for key, is_new in new.items():
        print(f"  {key:<56} {'NEW VERSION' if is_new else 'unchanged'}")
    if args.wayback:
        n = commitments.fetch_wayback(conn, insts, max_versions=args.wayback_limit)
        print(f"  wayback: {n} historical versions archived")
    if not new and not args.wayback:
        print("no commitment documents configured (add `commitments:` entries "
              "to config/institutions.yaml)")
    return 0


def cmd_report_policy_edits(_args) -> int:
    from .ingest import commitments
    conn = _conn()
    edits = commitments.policy_edits(conn)
    if not edits:
        print("no documents with multiple versions yet")
        return 0
    for e in edits:
        print(f"\n{e['institution_id']}/{e['doc_label']}: {e['n_versions']} versions "
              f"({e['first_seen']} → {e['last_seen']})")
        for v in e["versions"]:
            when = v["wayback_timestamp"] or v["retrieval_date"]
            print(f"  {when}  sha {v['sha256'][:12]}  {v['content_path']}")
    print("\nEach multi-version document is a potential silent-policy-edit "
          "finding; diff the content paths above.")
    return 0


def cmd_ingest_13f(args) -> int:
    from .ingest import thirteenf
    conn = _conn()
    insts = registry.load()
    cik = args.cik or insts[args.institution]["cik"]
    stats = thirteenf.ingest_13f(conn, cik, institution_id=args.institution,
                                 max_filings=args.max_filings)
    print(f"  {stats}")
    return 0


def cmd_enrich_lei(args) -> int:
    from .ingest import gleif
    conn = _conn()
    stats = gleif.enrich_from_votes(conn, limit=args.limit)
    print(f"  GLEIF enrichment: {stats}")
    return 0


def cmd_discover_npx(args) -> int:
    from .ingest.discover import discover_npx_filers
    cands = discover_npx_filers(args.name, max_candidates=args.limit)
    if not cands:
        print(f"  no N-PX-filing candidates for {args.name!r}")
        return 0
    print(f"  candidate N-PX filers for {args.name!r} "
          f"(PROPOSALS — verify before adding to the registry; wrong attribution "
          f"puts another fund's votes in this manager's mouth):")
    for c in cands:
        print(f"   CIK {c['cik']:>9}  N-PX={c['npx_filings']:>3}  latest={c['latest']}  {c['name']}")
    print("  add confirmed trust(s) under the institution's npx_ciks in "
          "config/institutions.yaml, then `glasshouse ingest npx --institution <id>`.")
    return 0


def cmd_doctor(args) -> int:
    from . import doctor
    conn = _conn()
    report_path, task_path = doctor.emit(conn)
    import json as _json
    report = _json.loads(open(report_path).read())
    for c in report["checks"]:
        mark = "ok " if c["ok"] else ("ERR" if c["severity"] == "error" else "WRN")
        print(f"  [{mark}] {c['name']}: {c['detail']}")
    print(f"\n  report → {report_path}")
    if task_path:
        print(f"  repair task → {task_path}")
        print("  hand it to the repair loop: claude --agent source-medic "
              f"-p \"$(cat {task_path})\"")
    return 0 if report["healthy"] else 1


def cmd_dedupe(_args) -> int:
    conn = _conn()
    n = ledger.dedupe_votes(conn)
    for acc in ledger.correct_13f_units(conn):
        print(f"  13-F {acc}: values were filed in thousands, converted to dollars and noted")
    total, dup = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(is_duplicate), 0) FROM votes "
        f"WHERE {ledger.NON_LEGACY_VOTE_SQL}").fetchone()
    print(f"  marked {dup:,} duplicate vote rows of {total:,} "
          f"(kept in ledger as filed; excluded from analytics); "
          f"{n - dup:,} more among unpromoted legacy rows")
    return 0


def cmd_backfill_institutions(args) -> int:
    import sqlite3
    # dry run gets a read-only handle: it cannot write
    conn = (sqlite3.connect(f"file:{ledger.DB_PATH}?mode=ro", uri=True)
            if args.dry_run else _conn())
    done = ledger.backfill_filing_institutions(conn, dry_run=args.dry_run)
    for acc, cik, inst in done:
        print(f"  {acc}  CIK {cik} -> {inst}")
    verb = "would set" if args.dry_run else "set"
    print(f"  {verb} institution_id on {len(done)} filings")
    if done and not args.dry_run:
        ledger.record_ingest_run(conn, "backfill-institutions", len(done), len(done))
    return 0


def cmd_integrity(_args) -> int:
    conn = _conn()
    problems = ledger.integrity_check(conn)
    hard_fail = False
    for reason in ledger.promotion_blockers(conn):
        print(f"  legacy_promotion                     BLOCKED: {reason}")
        hard_fail = True
    for check, rows in problems.items():
        status = "OK" if not rows else f"{len(rows)} rows"
        print(f"  {check:<36} {status}")
        if rows and check != "quarantined":
            hard_fail = True
    if problems["quarantined"]:
        print(f"\n  note: {len(problems['quarantined'])} quarantined rows are barred "
              f"from publication but valid as leads.")
    return 1 if hard_fail else 0


def _kv(pairs: list[str]) -> dict:
    """key=value CLI args → kwargs, with ints and booleans typed."""
    out = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"expected key=value, got {pair!r}")
        k, v = pair.split("=", 1)
        out[k] = (int(v) if v.lstrip("-").isdigit()
                  else {"true": True, "false": False}.get(v.lower(), v))
    return out


def cmd_engine(args) -> int:
    """Rebuild the derived evidence index from the ledger."""
    from . import engine
    try:
        stats = engine.build()
    except engine.EngineBuildError as exc:
        print(f"engine build refused: {exc}", file=sys.stderr)
        return 1
    for k, v in stats.items():
        print(f"  {k:<22} {v}")
    return 0


def cmd_screen(args) -> int:
    """Run the insight screens over the engine (read-only); every hit is a lead."""
    import json
    from pathlib import Path

    from . import engine, screens
    if args.which == "diff":
        snaps = screens.list_snapshots()
        if not snaps:
            print("error: no snapshots in data/screens/ (run `screen all --save`)", file=sys.stderr)
            return 2
        try:
            if args.against:
                old_p, new_p = Path(args.against), snaps[-1]
            elif len(snaps) >= 2:
                old_p, new_p = snaps[-2], snaps[-1]
            else:
                print("error: need two snapshots to diff (or --against FILE)", file=sys.stderr)
                return 2
            old, new = json.loads(old_p.read_text()), json.loads(new_p.read_text())
        except (OSError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"{old_p.name} -> {new_p.name}")
        print(screens.render_diff(screens.diff_snapshots(old, new), old, new))
        return 0
    if args.save and (args.which != "all" or args.year or args.include_ambiguous):
        print("error: --save needs a default `screen all` (no --year / --include-ambiguous)",
              file=sys.stderr)
        return 2
    try:
        eng = engine.Engine()
        res = screens.run(eng, args.which, year=args.year,
                          include_ambiguous=args.include_ambiguous)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(screens.render(res, top=args.top))
    if args.json:
        Path(args.json).write_text(json.dumps(res, indent=1, ensure_ascii=False))
    if args.save:
        path = screens.save_snapshot(screens.make_snapshot(
            res, screens.engine_built_at(eng), screens.git_commit()))
        print(f"snapshot saved: {path}")
    return 0


def cmd_ask(args) -> int:
    """Ask the evidence engine one question; prints the cited JSON envelope."""
    from . import engine
    if args.tool == "tools":
        import inspect
        for t in engine.TOOLS:
            fn = getattr(engine.Engine, t)
            sig = ", ".join(
                n if prm.default is inspect.Parameter.empty else f"[{n}]"
                for n, prm in inspect.signature(fn).parameters.items() if n != "self")
            doc = " ".join((fn.__doc__ or "").split()).split(". ")[0]
            print(f"  {t}({sig})\n      {doc}.".replace("..", "."))
        return 0
    try:
        print(engine.dumps(engine.call(args.tool, **_kv(args.params))))
    except (ValueError, TypeError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_story(args) -> int:
    """Where a story stands and the owner's steps. None of them publishes anything."""
    from pathlib import Path

    from . import story
    try:
        if args.step == "list":
            for d in sorted(p.parent for p in story.DESK_DIR.glob("*/plan.json")):
                missing = [s[0] for s in story.status(d.name) if not s[1]]
                print(f"  {d.name:<50} {'released' if not missing else 'waits for: ' + missing[0]}")
        elif args.step == "status":
            steps = story.status(args.slug)
            for name, ok, why in steps:
                print(f"  [{'ok ' if ok else '...'}] {name:<11} {why}")
            quoted, titles = story.outside_text(args.slug)
            for passage in quoted:
                print(f"  written by others, read it: “{passage}”")
            for title in titles:
                print(f"  counted vote, is it about the subject? {title}")
            for answer in story.answers_elsewhere(args.slug):
                print(f"  this firm answered about another story, read it: {answer}")
            return 0 if all(s[1] for s in steps) else 1
        elif args.step == "request":
            print(story.request(args.slug))
        elif args.step == "reply":
            answer = Path(args.answer_file).read_text() if args.answer_file else ""
            story.record_reply(args.slug, args.asked, args.deadline, answer, args.answered or "",
                               args.final)
            print("  noted")
        elif args.step == "finish":
            print(f"  read this file, then sign it: {story.finish(args.slug)}")
        elif args.step == "published":
            print("  published at: " + ", ".join(story.published(args.slug, args.url)))
            for name, ok, why in story.status(args.slug):
                if not ok:                 # noted all the same: a correction must find the place
                    print(f"  NOT IN ORDER, correct or take it down: {name}: {why}")
        else:
            places = story.notice(args.slug, args.step, args.text)
            print("  final.html now carries the notice. Sign it, then replace the text here:")
            print("\n".join(f"  - {u}" for u in places) or "  (no place on record)")
    except (ValueError, OSError) as exc:
        print(f"  {exc}")
        return 1
    return 0


def _passthrough(module: str, rest: list[str]) -> int:
    """Hand the remaining arguments to a tool module's own argument parser."""
    import importlib
    return importlib.import_module(f"glasshouse.{module}").main(rest) or 0


_PASSTHROUGH = {("audit",): "audit", ("explore",): "explorer"}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args_in = list(sys.argv[1:] if argv is None else argv)
    for prefix, module in _PASSTHROUGH.items():   # these tools own their argument parsing
        if tuple(args_in[:len(prefix)]) == prefix:
            return _passthrough(module, args_in[len(prefix):])
    p = argparse.ArgumentParser(prog="glasshouse")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-db").set_defaults(func=cmd_init_db)

    ing = sub.add_parser("ingest").add_subparsers(dest="what", required=True)
    enf = ing.add_parser("enforcement")
    enf.add_argument("--source", default="all",
                     choices=["all", "fed", "epa_echo"])
    enf.set_defaults(func=cmd_ingest_enforcement)
    np = ing.add_parser("nport")
    np.add_argument("--cik", required=True)
    np.add_argument("--institution")
    np.add_argument("--max-filings", type=int, default=1)
    np.set_defaults(func=cmd_ingest_nport)
    npx_p = ing.add_parser("npx")
    npx_p.add_argument("--cik")
    npx_p.add_argument("--institution")
    npx_p.add_argument("--max-filings", type=int, default=None)
    npx_p.add_argument("--max-tables", type=int, default=None,
                       help="stop after N proxyTables per exhibit (smoke tests)")
    npx_p.add_argument("--reingest", help="comma-separated accessions to re-fetch and "
                       "replace (e.g. stubs from a --max-tables run); needs --reason")
    npx_p.add_argument("--reason", help="why (logged in ingest_runs)")
    npx_p.add_argument("--legacy", action="store_true",
                       help="parse pre-2024 legacy HTML N-PX (historical depth); "
                            "votes tagged legacy_html and quarantined from releases")
    npx_p.add_argument("--legacy-proxyedge", action="store_true",
                       help="ingest July 2022-June 2023 Broadridge ProxyEdge text N-PX "
                            "(rows both independent parsers agree on, gated per filing); "
                            "tagged legacy_format; promoted into releases and analysis (see METHODOLOGY)")
    npx_p.add_argument("--legacy-iss", action="store_true",
                       help="ingest July 2022-June 2023 ISS-style N-PX, both the 'FORM N-Px "
                            "REPORT' text and the HTML-table layouts (rows both independent "
                            "parsers agree on, gated per filing); tagged iss_text / iss_html "
                            "and quarantined like --legacy-proxyedge")
    npx_p.add_argument("--legacy-issueno", action="store_true",
                       help="ingest July 2022-June 2023 N-PX in the 'Issue No.' text layout "
                            "(Schwab, VanEck, Hartford, Russell; rows both independent parsers "
                            "agree on, gated per filing; tagged issueno, promoted 2026-11-23) "
                            "and its HTML-table export (Putnam, Neuberger Berman; tagged "
                            "issueno_html, promoted 2026-11-23), and the 'Registrant Voted' text "
                            "layout (Global X; tagged regvoted) and its HTML-table rendering (The Advisors' Inner Circle Fund III / GQG; tagged regvoted_html), both promoted 2026-11-27, and Federated Hermes' one-row-per-vote table (tagged fedflat, promoted 2026-11-27) and Dodge & Cox's table (tagged dodgecox, promoted 2026-11-27)")
    npx_p.set_defaults(func=cmd_ingest_npx)
    com = ing.add_parser("commitments")
    com.add_argument("--wayback", action="store_true",
                     help="also archive historical versions from the Wayback Machine")
    com.add_argument("--wayback-limit", type=int, default=10)
    com.add_argument("--purge-errors", action="store_true",
                     help="remove already-ingested error pages (rotted-URL 404s) "
                          "that masquerade as policy versions")
    com.set_defaults(func=cmd_ingest_commitments)
    t13 = ing.add_parser("13f")
    t13.add_argument("--cik")
    t13.add_argument("--institution")
    t13.add_argument("--max-filings", type=int, default=1)
    t13.set_defaults(func=cmd_ingest_13f)

    rep = sub.add_parser("report").add_subparsers(dest="which", required=True)
    rep.add_parser("policy-edits").set_defaults(func=cmd_report_policy_edits)

    enr = sub.add_parser("enrich").add_subparsers(dest="how", required=True)
    lei = enr.add_parser("lei", help="resolve voted issuers' ISINs via GLEIF (LEI, legal name, country)")
    lei.add_argument("--limit", type=int, default=None)
    lei.set_defaults(func=cmd_enrich_lei)


    sub.add_parser("doctor", help="self-diagnosis: source freshness, integrity, "
                   "queues; emits a repair task for the source-medic agent"
                   ).set_defaults(func=cmd_doctor)

    dn = sub.add_parser("discover-npx", help="find a manager's N-PX-filing fund-trust "
                        "CIKs (proposals to verify, never auto-attributed)")
    dn.add_argument("name", help="manager name to search, e.g. 'Invesco'")
    dn.add_argument("--limit", type=int, default=12)
    dn.set_defaults(func=cmd_discover_npx)



    rel = sub.add_parser("release", help="build a versioned, checksummed, "
                         "self-describing release bundle (CSV/Parquet + manifest "
                         "+ datapackage) — the citable artifact for the world")
    rel.add_argument("--version", default=None,
                     help="release version label (default: today's date)")
    rel.add_argument("--no-parquet", action="store_true",
                     help="emit CSV only (skip Parquet even if pyarrow is installed)")
    rel.add_argument("--with-sqlite", action="store_true",
                     help="also bundle a SQLite browse view (≈doubles size; "
                          "CSV/Parquet are the canonical formats)")
    rel.add_argument("--no-derived", action="store_true",
                     help="skip the derived tables (no engine "
                          "currency check; DATASHEET.md says so)")
    rel.set_defaults(func=cmd_release)

    rs = sub.add_parser("restore", help="create the ledger from a release bundle "
                        "(verifies MANIFEST.sha256; refuses to overwrite data) so "
                        "`engine build` works without a full SEC ingest")
    rs.add_argument("bundle", help="release directory, e.g. data/releases/v2026-11-17")
    rs.set_defaults(func=cmd_restore)




    eng = sub.add_parser("engine", help="the evidence engine: rebuild the derived, "
                         "proposal-level index an investigator queries")
    eng.add_subparsers(dest="action", required=True).add_parser(
        "build").set_defaults(func=cmd_engine)
    ask = sub.add_parser("ask", help="ask the evidence engine one question "
                         "(`glasshouse ask tools` lists them); prints cited JSON")
    ask.add_argument("tool")
    ask.add_argument("params", nargs="*", help="key=value arguments")
    ask.set_defaults(func=cmd_ask)
    scr = sub.add_parser("screen", help="insight screens over the engine (S1 walk-back, S2 say vs do, "
                         "S3 peer outlier, S4 unexplained shift, S5 ESG-labelled funds, S6 internal split): ranked leads, never findings")
    scr.add_argument("which", choices=["S1", "S2", "S3", "S4", "S5", "S6", "all", "diff"],
                     help="a screen, `all`, or `diff` (latest snapshot vs the previous one)")
    scr.add_argument("--save", action="store_true",
                     help="with `all`: write data/screens/<engine build date>.json")
    scr.add_argument("--against", help="with `diff`: the older snapshot file to compare with")
    scr.add_argument("--year", type=int)
    scr.add_argument("--include-ambiguous", action="store_true",
                     help="keep proposals whose direction is uncertain (default: excluded, counted)")
    scr.add_argument("--top", type=int, default=20, help="rows shown (JSON has all)")
    scr.add_argument("--json", help="write every candidate, all fields, to this file")
    scr.set_defaults(func=cmd_screen)
    st = sub.add_parser("story", help="stories built from records: status and the owner's steps "
                        "(see story.py)").add_subparsers(dest="step", required=True)
    for step, extra in (("list", ()), ("status", ("slug",)), ("request", ("slug",)),
                        ("finish", ("slug",)), ("published", ("slug", "url")),
                        ("correction", ("slug", "text")), ("retraction", ("slug", "text")),
                        ("reply", ("slug",))):
        sp = st.add_parser(step)
        for name in extra:
            sp.add_argument(name)
        if step == "reply":
            sp.add_argument("--asked", required=True, help="day you sent the request, YYYY-MM-DD")
            sp.add_argument("--deadline", required=True)
            sp.add_argument("--answered", help="day the answer came")
            sp.add_argument("--answer-file")
            sp.add_argument("--final", action="store_true",
                            help="the firm's full answer: no need to wait for the deadline")
        sp.set_defaults(func=cmd_story)
    for name, module, helptext in (
            ("audit", "audit", "accuracy audit: seeded sample of shipped votes checked "
             "against the SEC filings (sample / check / summary)"),
            ("explore", "explorer", "build the static in-browser explorer of a release")):
        pt = sub.add_parser(name, add_help=False, help=helptext)
        pt.add_argument("rest", nargs=argparse.REMAINDER)
        pt.set_defaults(func=lambda a, m=module: _passthrough(m, a.rest))

    sub.add_parser("integrity").set_defaults(func=cmd_integrity)
    bf = sub.add_parser("backfill-institutions", help="set institution_id on filings that "
                        "lack one, where the CIK maps to exactly one registered institution")
    bf.add_argument("--dry-run", action="store_true")
    bf.set_defaults(func=cmd_backfill_institutions)
    sub.add_parser("dedupe", help="mark exact-duplicate vote rows so analytics "
                   "never sum the same shares twice").set_defaults(func=cmd_dedupe)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
