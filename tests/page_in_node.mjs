// Runs the explorer page's own script with a small stand-in for the browser and the database.
// usage: node page_in_node.mjs <index.html>; prints one JSON object (tests/test_explorer.py reads it).
import fs from "fs";
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.hidden = false; this.h = {}; }
  append(...k) { this.kids.push(...k); } prepend(...k) { this.kids.unshift(...k); }
  replaceChildren(...k) { this.kids = k; this._v = undefined; }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener(t, f) { this.h[t] = f; }
  set textContent(t) { this.kids = [t]; } get textContent() { return this.text; }
  querySelector(t) { return this.kids.find((k) => k.tag === t); } get childNodes() { return this.kids; }
  set value(v) { this._v = v; } get value() { return this._v ?? this.kids[0]?.attrs?.value ?? ""; }
  get text() { return this.kids.map((k) => (k instanceof Node ? k.text : String(k))).join(" "); }
}
const made = {}, document = { createElement: (t) => new Node(t), createTextNode: (t) => t,
  getElementById: (i) => (made[i] ??= new Node(i)) };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// The manager "slow" takes long to answer, every other one is quick.
const conn = { async query(sql) {
  const inst = sql.match(/institution(?:_id)? = '(\w+)'/)?.[1];
  await wait(inst === "slow" ? 25 : 2);
  let rows = [];
  if (/votekeys/.test(sql)) rows = [{ k: inst === "outside" ? "EXTERNAL" : null, n: 250 }];
  else if (/AS elsewhere/.test(sql)) rows = [{ funds: 1, npx: 1, pay: 0, elsewhere: 250, decisions: 250 }];
  else if (/voting_scope_notes/.test(sql)) rows = [{ note: "note on " + inst }];
  else if (/GROUP BY 1,2,3 ORDER BY 1 DESC/.test(sql)) rows = [{ season: "votes of " + inst, wb: "shares", undo: 0, items: 250, f: 100, a: 150 }];
  else if (/^SELECT count\(\*\) AS n FROM pd/.test(sql)) rows = [{ n: 250 }];
  else if (/LIMIT 100 OFFSET/.test(sql)) {
    const from = Number(sql.match(/OFFSET (\d+)/)[1]);
    rows = Array.from({ length: Math.min(100, 250 - from) }, (_, i) => ({ meeting_date: "2026-05-01", issuer_name: "C" + (from + i), description: "d", position: "FOR", n_lines: 1, weight_basis: "shares", themes: "", undo: 0, source_url: "x", accession: "1" }));
  }
  const fields = Object.keys(rows[0] || {}).map((name) => ({ name }));
  return { schema: { fields }, toArray: () => rows };
} };
const code = fs.readFileSync(process.argv[2], "utf8").match(/<script type="module">([\s\S]*?)<\/script>/)[1]
  .replace(/^import .*$/m, "").replace(/init\(\)\.catch[\s\S]*$/, "").replace("let db, conn;", "let db;");
const page = new Function("document", "Node", "conn", code + "\nreturn { on, onInstitution, moreBallots };")(document, Node, conn);
const pick = (v) => { document.getElementById("inst").value = v; return page.on(page.onInstitution)(); };
const out = {};
for (const ms of [1, 30, 60, 90, 120, 160, 200]) {
  const first = pick("slow"); await wait(ms); const second = pick("quick"); await Promise.all([first, second]);
  out[ms] = { visible: !made.results.hidden, seasons: made.seasons.text, notes: made.notes.text };
}
await Promise.all([page.on(page.moreBallots)(), page.on(page.moreBallots)()]);
out.companies = made.ballots.querySelector("tbody").kids.map((r) => r.kids[1].text);
await pick("outside");
out.outside = { chosen: made.adv.value, policies: made.timeline.text, visible: !made.results.hidden };
console.log(JSON.stringify(out));
