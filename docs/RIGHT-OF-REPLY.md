# Right of reply (DRAFT: the owner decides)

**Status:** draft written 2026-11-30 for the owner. Nothing here is in force until the
owner adopts it. Items marked **[OWNER DECIDES]** are open choices, not settled policy.

This policy covers any use of a story (`glasshouse story`) that names a
financial institution. It does not cover the dataset itself. The dataset is a factual
compilation from public filings and makes no claim about anyone; errors in it go
through the public "Report a data error" form and [CORRECTIONS.md](CORRECTIONS.md).

## When it applies

Before any finding that names an institution is published, sent to a journalist or
partner, or used in any way outside this project, that institution is offered the
chance to respond. `glasshouse story request <slug>` prepares the request; the program will not
finish a story before the answer, or the end of the time allowed, is on file. That a story
passed its checks proves that the record says what the text says, not that the text has
understood the record.

## What is sent

- The specific factual statements about the institution, each with its primary source:
  the SEC filing, the archived policy version and its date, and the quoted sentence.
  The full text is not sent.
- A plain question: are these facts accurate and complete, and is there context we
  are missing? Examples: a policy exception, a sub-adviser, a vote later corrected by
  an amended filing, or a proposal whose wording we read wrongly.
- Who is asking, and how the response will be used.

## Timing

- The institution gets **[OWNER DECIDES: e.g. 10 working days]** to respond.
  Nothing is published before that time is up.
- If it asks for more time with a reason, it gets **[OWNER DECIDES]** more.

## What happens with the response

- **A factual error shown:** the draft is corrected or dropped. If the error is in the
  dataset, it is recorded in CORRECTIONS.md and fixed in the next release.
- **Context offered:** it is reflected fairly in anything published, in the
  institution's own words where short, and summarised otherwise.
- **No response:** that is stated plainly ("did not respond by <date>"), never treated
  as agreement.
- **Pressure is not a reason to drop accurate facts.** That includes legal threats.
  Every threat goes to the owner and to legal advice before any reply.

## What is never done

- Statements about motive or intent. The record shows what was written and how votes
  were cast, not why.
- Publishing a lead as a finding, or a name-level match as established.
- Sending anything automatically. Every message is written and sent by a person (see
  the project's no-self-send rule).

## Records

- Each request and each response is kept with its date in `data/private/`. That
  folder is never published.
- The published record of a finding notes that a right of reply was offered, when it
  was offered, and whether a response came.

## Who does what

| Step | Who |
|---|---|
| Decide that a draft is worth using | owner |
| Prepare the fact list with sources | can be prepared by the tools; checked by the owner |
| Choose the contact and send the request | owner (or a partner newsroom under its own policy) |
| Judge the response; correct or drop the draft | owner |
| Legal review where needed | owner, with counsel |

**[OWNER DECIDES]:** whether findings are published by this project at all, or only
offered to partner newsrooms under their own right-of-reply rules. In the second case
this document is the minimum standard such a partner must meet.
