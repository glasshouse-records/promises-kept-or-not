# Known gaps

What the dataset does not cover, or covers only partly. The data was frozen on 2026-11-29.
**No data about a manager, fund or year does not mean a clean record.** Votes whose voting
adviser is not proven carry `UNRESOLVED` or no label, and are never compared with a policy.

## All managers

- Only votes of US-registered funds (Form N-PX). Separate accounts and non-US funds are not in it. Exception: UBS, BNP
  Paribas, Bank of America and part of Goldman Sachs stand here with their own reports as institutional managers, which
  hold only votes on executive pay, for all their accounts (`filings.report_type`).
- How much of a manager's votes it cast itself, how much outside advisers cast and how much is unknown stands in
  `COVERAGE.json` and in the table of managers in the datasheet. Look there before you quote a firm: for some most is unknown.
- **Who proposed an item is the filer's own word.** Where it left the field out, or marked every item as management's, an item
  counts as a shareholder proposal only if its title says so. Proposals whose title does not are missing from `proposal_decisions`:
  mainly Global X July 2023 to June 2025, Diamond Hill July 2023 to June 2024 and Artisan July 2024 to June 2025, and single ones for
  J.P. Morgan, John Hancock, BlackRock and others.
- One proposal can stand in two rows of one manager if its filings word it in two ways (24 known cases; in 8 the two rows
  give different answers, for example Walt Disney 2024-04-03, political spending). Whether a proposal's direction is unclear is
  also judged by wording, so one item can count for one manager and be set apart for another (27 known meetings).
- Votes repeated inside or across filings are counted as filed where it cannot be shown which is wrong: two VictoryShares ETFs
  (S000080688, S000080690), Thrivent 4,750 lines of 2026, Morgan Stanley China A Share Fund 661 lines, VanEck 7 lines.
- EPA's own case page and its bulk file can differ: for Marathon Oil (05-1999-0757) the page says $3,904,000, the file and this
  dataset $3,700,000.
- The word lists behind the themes miss proposals whose title does not say what they are about; see the table in `METHODOLOGY.md`.
- Many registrants are left out on purpose: bond, municipal and money-market funds, funds of
  funds, and trusts voted entirely by outside sub-advisers.
- `aum_usd_tr` in the registry is an unverified estimate and is not published as a fact.
- A policy version is dated by when it was demonstrably public. Editions between two captures
  can be missing. Texts printed in a fund's SAI are often dated later than the manager's own
  website edition.
- Vanguard's website has refused this project's program (error 403) at both of its US policy pages on
  every attempt since 2026-12-21. The last capture is of 2026-12-18; a later change would not be seen here.
  Vanguard's fund SAIs on EDGAR print both policies, but they are not read as versions yet.
- The 2022-23 voting year comes from text and HTML filings (`legacy_format` set). It has no
  share counts and is incomplete.

## The 2022-23 voting year

- About 356,000 lines (289 fund headings) are not in it because their fund heading matches no
  series in the filing or in the SEC's own series list.
- Not read: Fidelity's own table layout, Templeton VIP (0001137439-23-001048), Franklin filings
  without a fund heading (0001741773-23-002865), First Trust ETF IV (0001445546-23-005285) and
  KBI (0001135428-23-000180).
- Rejected because two parsers disagreed: 0000318478-23-000007 (BNY), 0001081400-23-000482
  (Allspring), 0001135428-23-000176 and -000148 (GQG trust), 0001193125-23-221493 (Virtus),
  0000940394-23-001009 (Morgan Stanley), 0001438934-23-000374 and -000377 (Parametric).
- Items whose text is repeated within one meeting, without an item number, cannot be told apart
  in 23,772 lines.

## Manager by manager

| Manager | What is missing or uncertain |
|---|---|
| AllianceBernstein | SAIs of 2021 and before; website captures after 2025-07 |
| American Century | SAIs before 2022; Asset Allocation Portfolios; the 2025 votes of Focused Dynamic Growth Fund (its report holds other funds' votes) |
| Artisan | the 2026 report names 21 funds and holds votes for 6; shareholder decisions of July 2024 to June 2025 are incomplete (see above) |
| BlackRock | Master Investment Portfolio masters other than International Tilts; ten series without a proven voting team; funds that also apply the climate guidelines are labelled plain `BIS` |
| Bank of America, BNP Paribas, UBS | executive-pay votes only; none has a US fund trust whose votes it casts itself |
| BNY Mellon | two registrants only; the Appreciation Fund is voted by Fayez Sarofim & Co. (`EXTERNAL`), the others by Newton (`NEWTON`), whose policy is not archived; votes at companies with a bank in the United States are `UNRESOLVED` |
| Brown Advisory | `EXTERNAL` series rest on the SAI's wording "Adviser or Sub-Advisers, as applicable" |
| Calvert (Morgan Stanley) | Eaton Vance equity registrants |
| Capital Group | Fixed Income ETF Trust, KKR ETFs, Portfolio Series, American High-Income Trust |
| Citigroup, PIMCO (Allianz), Wells Fargo | no votes and no policy versions |
| Columbia | the separate Responsible Investment policy; its filings from August 2023 in the older format |
| Dimensional | **its reports of 2025 and 2026 stop at 500,000 records: most votes of June 2025 and all 2026 votes of 15 funds are missing**; master-fund filings before July 2023; social and sustainability series are set beside the standard text before 2024-02-28, as the SAI then said |
| Dodge & Cox | website editions of March 2023 and March 2024 (the SAI-printed text is on file) |
| Domini | older website editions; the last sentence of the 2022 text is cut off in the filing itself |
| Federated Hermes | the 2024 votes of Federated Hermes Index Trust (0001623632-24-001418 gives the wrong dates); the May 2026 edition of the Hermes policy; the Core Trust |
| Fidelity | trusts added in November 2026 are labelled from SAIs of July 2025 on; Covington Trust mixes funds voted by Geode and by Fidelity |
| First Trust | no policy text of its own before 2023-04-28; funds voted by a sub-adviser (Vest, WCM, Energy Income Partners, Stonebridge, Confluence, TCW and others) are labelled `EXTERNAL` from their own SAIs |
| Franklin Templeton, Putnam | Mutual Series, Templeton Growth and Templeton Funds and the ETF, Strategic and VIP trusts are `UNRESOLVED`; Putnam meetings before each trust's first SAI are `PUTNAM_EARLIER` |
| Global X | the Catholic and ESG voting addenda are named in the SAIs but never printed; those series have no policy text |
| GQG | its funds sit in a trust shared with other firms; only the GQG funds' votes are kept under its name |
| Goldman Sachs | Goldman Sachs Trust II (several managers) is `UNRESOLVED` |
| Guggenheim | only the SAI's summary of the policy, not the full text; none for its two closed-end funds |
| Harris / Oakmark | its series inside Natixis trusts are not set beside Harris's policy |
| Invesco | the 2025 votes of Exchange-Traded Fund Trust II (its report holds no vote table); one trust is unlabelled; QQQ Trust is not included |
| Janus Henderson | the policy summary printed before 2023; the March 2023 and February 2024 website editions |
| JPMorgan | Undiscovered Managers Funds; one 2026 filing without a vote table |
| Lord Abbett | website editions from November 2022 to February 2025 are on file only as printed in SAIs |
| MFS | editions before 2023; municipal trusts |
| Morgan Stanley | SAIs before 2023; three small registrants |
| Natixis, Virtus | Vaughan Nelson, Gateway, AEW, Duff & Phelps, SGA, NFJ, Westchester and AlphaSimplex series are `UNRESOLVED`; Virtus closed-end funds |
| Neuberger Berman | some fund codes in its filings are placeholders; its site blocks automated reading, so there is no direct copy; the Wayback Machine is used |
| New York Life | about 10% of its votes are `UNRESOLVED`; about two weeks in August and September 2024 may carry the wrong adviser label (`NYLIM` instead of `INDEXIQ`) |
| Nuveen | SAIs before 2023 (earlier meetings unlabelled) |
| Pacer | its policy is the Glass Lewis text as printed in the SAI |
| Parametric | its site blocks automated reading; its current policy is not archived; the Morgan Stanley policy headed January 2026 is on file only from 2026-04-28, although filings of 2026-01-27 (0001133228-26-000712) and 2026-02-26 (0001133228-26-002298) print it too: their copies differ, so the program took none |
| Parnassus | no 2026 edition for Funds II |
| PGIM | 7 lines of two meetings (Amrize, Link REIT) that its corrected report of November 2026 no longer holds; 8,579 lines of meetings outside the year of the report; PGIM Quantitative Solutions and PGIM, Inc. publish no full policy; multi-manager and target-date funds are `UNRESOLVED` |
| Principal | the capture of 2025-05-30 is a picture of text and cannot be read; nothing from its website before February 2025 |
| ProShares | the policy says it follows ISS guidelines, which are copyrighted and not archived |
| State Street | votes at some 300 companies that own a bank in the United States are `UNRESOLVED` from July 2023 (see below); the reports of August 2026 hold no vote at them; votes that fund holders direct themselves cannot be told apart |
| T. Rowe Price | four smaller registrants |
| Thornburg | version 2027-01-02 lacks the policy as printed in the ETF trust's filings of 2026-12-17 (0001999371-26-027870) and 2026-12-29 (0001999371-26-028651), a new edition whose two printings differ in a few words. It ends differently from the earlier ones, so the program did not find it; it can read it now |
| Thrivent | publishes no stand-alone policy; January to April 2023 is `UNRESOLVED` for the Series Fund |
| Vanguard | 32 index funds let investors choose a voting policy, so one line of votes can follow several policies; multi-adviser funds are unlabelled; its US policy texts are not in force for companies elsewhere; one of nine reports of Vanguard Wellington Fund for 2022-23 is missing (0001104659-23-095588) |
| VanEck | some lines in its 2024 filings are garbled as filed and are left out; the China funds' sub-adviser may be the voter |
| Victory Capital | the 2024 votes of Pioneer Series Trust VII (its report holds another trust's votes); meetings from 2025-04-01 to 2025-07-24 of the former Pioneer funds are `UNRESOLVED`; the full 46-page policy is gone from its site |
| Voya | four trusts have only a few votes; the May 2022 edition |
| WisdomTree | its 2024 report says "Yes" for 1,353 votes, which is counted as no vote; votes no series itself: all its votes are `EXTERNAL`, and it has no policy of its own |

**How State Street's bank shares were recognised.** The fund documents speak of "certain" banks and name none. The list
(`issuer_adviser` in `config/institutions.yaml`) holds companies with a bank in the United States that stand in State Street's
reports until June 2025 and in none of August 2026, while BlackRock and Vanguard voted at nearly all of them, and US banks that
were taken over before. The gap of 2026 and the Board's list may not be the same; a company can be on ours by mistake, or
missing. That is why the votes say `UNRESOLVED`: nobody is named as the voter. BNY leaves the shares of banks of which it holds about
5% to ISS and names none either; the same list is used for it. Whether other managers do this was not searched.

**What is left out at a proxy fight.** A seat on the board at a US company is never a row of `proposal_decisions`; a seat voted
through US-listed shares of a foreign company is left out there too, but only where the filing prints the ISIN: most filings of
2022-23 do not, and there such rows remain (Petrobras, Vale), without a country. Two items at
Abcam (2023-07-12) also remain: one names a director for executive chairman, one removes directors appointed later. Where a filing calls a nominee a rival's, or two
managers file a seat at a US company as a shareholder's item, all director rows of that meeting are left out of
`director_decisions`, also where the rival gave up before the vote. A foreign company whose shares exist here only in their US-listed
form counts as a US company. The vote lines all stay in `votes`.

**Pay votes marked as shareholders' items.** An item the filer marks as proposed by a shareholder is not in `pay_decisions`. In
about ten rows the filer marked management's own pay item so (Sensata, LiveOne, Philips, Parkland, Dye & Durham, UBS); they stand
among the shareholder proposals, as filed.

**Few shares.** A row that rests on less than 5% of the shares a manager voted at a meeting is left out. Nearly always the same item
stands in another row in other words. Where it does not, the decision is only in `votes`.

**Share counts a million times too large.** Twelve filings of 2024 lost the decimal point in batches of about 500 lines
(3458.000000 became 3458000000), in `shares_voted` and `shares_on_loan`. The decisions are weighted with the right counts;
`votes` shows them as filed. Do not add up shares over these filings: AQR 0001085146-24-004449; Capital Group
0001104659-24-094813, -094816; GMO 0001104659-24-093119; Lazard 0000930413-24-002508; Lord Abbett 0000930413-24-002537,
-002539; New York Life 0001839882-24-027846, -027852; WisdomTree 0001214659-24-015849, -015850, -015851.

Something missing here, or wrong in the data? Use the "Report a data error" form.
