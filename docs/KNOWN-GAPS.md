# Known gaps

What the dataset does not cover, or covers only partly. The data was frozen on 2026-11-29.
**No data about a manager, fund or year does not mean a clean record.** Votes whose voting
adviser is not proven carry `UNRESOLVED` or no label, and are never compared with a policy.

## All managers

- Only votes of US-registered funds (Form N-PX). Separate accounts, non-US funds and the
  managers' own institutional reports are not in it.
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
| American Century | SAIs before 2022; Asset Allocation Portfolios |
| BlackRock | Master Investment Portfolio masters other than International Tilts; ten series without a proven voting team; funds that also apply the climate guidelines are labelled plain `BIS` |
| Bank of America, BNP Paribas, UBS | executive-pay votes only; none has a US fund trust whose votes it casts itself |
| Brown Advisory | `EXTERNAL` series rest on the SAI's wording "Adviser or Sub-Advisers, as applicable" |
| Calvert (Morgan Stanley) | Eaton Vance equity registrants |
| Capital Group | Fixed Income ETF Trust, KKR ETFs, Portfolio Series, American High-Income Trust |
| Citigroup, PIMCO (Allianz), Wells Fargo | no votes and no policy versions |
| Columbia | the separate Responsible Investment policy; its filings from August 2023 in the older format |
| Dimensional | master-fund filings before July 2023; social and sustainability series are set beside the standard text before 2024-02-28, as the SAI then said |
| Dodge & Cox | website editions of March 2023 and March 2024 (the SAI-printed text is on file) |
| Domini | older website editions; the last sentence of the 2022 text is cut off in the filing itself |
| Federated Hermes | the May 2026 edition of the Hermes policy; the Core Trust |
| Fidelity | trusts added in November 2026 are labelled from SAIs of July 2025 on; Covington Trust mixes funds voted by Geode and by Fidelity |
| First Trust | no policy text of its own before 2023-04-28; Vest, WCM and Energy Income Partners series are labelled from their own SAIs |
| Franklin Templeton, Putnam | Mutual Series, Templeton Growth and Templeton Funds and the ETF, Strategic and VIP trusts are `UNRESOLVED`; Putnam meetings before each trust's first SAI are unlabelled |
| Global X | the Catholic and ESG voting addenda are named in the SAIs but never printed; those series have no policy text |
| GMO, GQG | the GQG funds sit in a shared trust: only about 7% of the lines filed under `gqg` are GQG funds, the rest are other advisers' and unlabelled |
| Goldman Sachs | Goldman Sachs Trust II (several managers) is `UNRESOLVED` |
| Guggenheim | only the SAI's summary of the policy, not the full text; none for its two closed-end funds |
| Harris / Oakmark | its series inside Natixis trusts are not set beside Harris's policy |
| Invesco | one trust is unlabelled; QQQ Trust is not included |
| Janus Henderson | the policy summary printed before 2023; the March 2023 and February 2024 website editions |
| JPMorgan | Undiscovered Managers Funds; one 2026 filing without a vote table |
| Lord Abbett | website editions from November 2022 to February 2025 are on file only as printed in SAIs |
| MFS | editions before 2023; municipal trusts |
| Morgan Stanley | SAIs before 2023; three small registrants |
| Natixis, Virtus | Vaughan Nelson, Gateway, AEW, Duff & Phelps, SGA, NFJ, Westchester and AlphaSimplex series are `UNRESOLVED`; Virtus closed-end funds |
| Neuberger Berman | its site blocks automated reading, so there is no direct copy; the Wayback Machine is used |
| New York Life | about 11% of its votes are `UNRESOLVED`; about two weeks in August and September 2024 may carry the wrong adviser label (`NYLIM` instead of `INDEXIQ`) |
| Nuveen | SAIs before 2023 (earlier meetings unlabelled) |
| Pacer | its policy is the Glass Lewis text as printed in the SAI |
| Parametric | its site blocks automated reading; its current policy is not archived |
| Parnassus | no 2026 edition for Funds II |
| PGIM | PGIM Quantitative Solutions and PGIM, Inc. publish no full policy; multi-manager and target-date funds are `UNRESOLVED` |
| Principal | the capture of 2025-05-30 is a picture of text and cannot be read; nothing from its website before February 2025 |
| ProShares | the policy says it follows ISS guidelines, which are copyrighted and not archived |
| T. Rowe Price | four smaller registrants |
| Thrivent | publishes no stand-alone policy; January to April 2023 is `UNRESOLVED` for the Series Fund |
| Vanguard | about 40 index funds let investors choose a voting policy, so one line of votes can follow several policies; multi-adviser funds are unlabelled; its US policy texts are not in force for companies elsewhere |
| VanEck | some lines in its 2024 filings are garbled as filed and are left out; the China funds' sub-adviser may be the voter |
| Victory Capital | meetings from 2025-04-01 to 2025-07-24 of the former Pioneer funds are `UNRESOLVED`; the full 46-page policy is gone from its site |
| Voya | four trusts have only a few votes; the May 2022 edition |
| WisdomTree | votes no series itself: all its votes are `EXTERNAL`, and it has no policy of its own |

Something missing here, or wrong in the data? Use the "Report a data error" form.
