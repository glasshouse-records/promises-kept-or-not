"""Polarity guard for the contradiction engine — voting AGAINST a proposal
is only a contradiction when the proposal ADVANCES the theme. Found 2026-06-15
in an interactive council review: ~half of one live batch were false positives
(anti-DEI proposals, anti-ESG counter-reports, case-by-case policies), one of
which would have been a backwards, defamatory accusation."""

from glasshouse.contradictions import proposal_is_oppositional


def test_anti_dei_revisit_genre_is_oppositional():
    # The anti-ESG "revisit/revising DEI" genre — voting AGAINST DEFENDS diversity,
    # so it must NOT count as diversity-hypocrisy (found in audit 2026-06-28).
    assert proposal_is_oppositional("Report on Delays in Revising Diversity, Equity, and Inclusion (DEI) Initiatives")
    assert proposal_is_oppositional("Advisory Vote to Revisit DEI in Executive Compensation")
    assert proposal_is_oppositional("Proposal to reevaluate the company's diversity programs")
    # The "risks OF DEI" anti-ESG genre — DEI framed as the risk (anti).
    assert proposal_is_oppositional("Report on the Risks of the Company's DEI Program")
    assert proposal_is_oppositional("Report on DEI and Related Risks")
    assert proposal_is_oppositional("Shareholder proposal requesting report on the risks of maintaining DEI efforts")
    # CORRECTED 2026-07-06: "DEI goals in executive pay" was previously assumed
    # to mean "ADD DEI goals" (pro). Web-verified reality — the National Legal
    # and Policy Center's version asks to ELIMINATE DEI goals from executive
    # pay — makes the title polarity-ambiguous, so it is excluded, not counted.
    assert proposal_is_oppositional("Shareholder proposal on DEI goals in executive pay incentives")
    # A clearly pro-diversity proposal still counts.
    assert not proposal_is_oppositional("Report on board diversity")
    # …and environmental risk-disclosure stays pro (the harm is the risk, not the program).
    assert not proposal_is_oppositional("Report on Risks Related to Biodiversity and Nature Loss")
    assert not proposal_is_oppositional("Report on financial risks related to climate change")


def test_anti_theme_proposals_are_oppositional():
    # The Apple #1 case: voting AGAINST "cease DEI" DEFENDS diversity.
    assert proposal_is_oppositional("A shareholder proposal entitled 'Request to Cease DEI Efforts'")
    assert proposal_is_oppositional("Proposal to eliminate the company's net-zero commitments")
    assert proposal_is_oppositional("Report on climate risks to retirement plan beneficiaries")
    assert proposal_is_oppositional("Request for an alternative emissions report")
    assert proposal_is_oppositional("Adopt merit-based hiring and end DEI programs")


def test_pro_theme_proposals_are_not_oppositional():
    # Genuine pro-theme proposals — voting AGAINST these IS a contradiction.
    assert not proposal_is_oppositional("Report on lobbying alignment with the company's climate goals")
    assert not proposal_is_oppositional("Shareholder proposal requesting an anti-corruption report")
    assert not proposal_is_oppositional("Report on board diversity and inclusion metrics")
    # Oppositional VERB aimed at a HARM (not the theme's own program) is pro-theme.
    assert not proposal_is_oppositional("Proposal to end the use of forced labour in the supply chain")
    assert not proposal_is_oppositional("Report on efforts to eliminate deforestation")


def test_anti_dei_executive_pay_proposals_excluded():
    """Fatal live bug (2026-07-06): the 2024-25 anti-DEI campaign flooded
    ballots with "DEI goals in executive pay" proposals. The National Legal
    and Policy Center's version asks companies to ELIMINATE DEI goals from
    executive pay — voting AGAINST it is consistent with a diversity
    commitment, not a gap. The title alone can't distinguish 'eliminate DEI
    pay goals' (anti) from 'link pay to DEI' (pro), so these are excluded from
    gap-scoring. 445 such votes had leaked into the board-diversity rate."""
    for d in [
        "Shareholder Proposal Regarding DEI Goals in Executive Pay Incentives",
        "Shareholder proposal relating to DEI goals in executive pay incentives",
        "Vote on shareowner proposal regarding DEI goals in executive pay",
        "Advisory Vote to Revisit DEI in Executive Compensation.",
        "Shareholder Proposal: Regarding Report on Effectiveness of DEI Efforts",
    ]:
        assert proposal_is_oppositional(d), f"leaked anti/ambiguous DEI proposal: {d!r}"


def test_genuine_pro_diversity_proposals_still_count():
    """The fix must NOT gut real pro-diversity gaps: a plain civil-rights
    audit or a board-diversity report is pro-theme; voting it down is a real
    gap and must keep counting."""
    for d in ["Shareholder Proposal - Civil Rights Audit",
              "Shareholder proposal on a civil rights audit",
              "Report on board diversity and inclusion metrics",
              "Shareholder proposal requesting a report on board diversity"]:
        assert not proposal_is_oppositional(d), f"real pro-diversity gap dropped: {d!r}"


def test_asset_retirement_obligations_is_not_a_retirement_plan_ask():
    # Real wordings (N-PX): a climate-disclosure ask about decommissioning
    # liabilities (an accounting term), not the anti-ESG retirement-plan genre.
    for t in ("Report on Impact of Climate Transition on Asset Retirement Obligations",
              "SP 2: Report on the Impact of the Energy Transition on Asset Retirement Obligations",
              "Shareholders request that the Board provide an audited report estimating the quantitative "
              "impacts a range of climate transition scenarios on all asset retirement obligations"):
        assert not proposal_is_oppositional(t), t
    # The genuine anti-ESG retirement-plan wordings still match.
    for t in ("Report on the impact of climate policies on retirement plan beneficiaries",
              "Report on the risks to pension fund shareholder returns",
              "Report on costs to retirement savers of ESG investing"):
        assert proposal_is_oppositional(t), t


def test_titles_that_give_a_goal_up_do_not_ask_for_more():
    for title in ("Withdraw from Net Zero Climate Alliances", "Discontinue Climate Reporting",
                  "Suspend Greenhouse Gas Targets", "Abandon Climate Goals"):
        assert proposal_is_oppositional(title), title
    for title in ("Phase Out Greenhouse Gas Emissions", "Report on Climate Transition Plan",
                  "Adopt Greenhouse Gas Targets", "Report on Lobbying Payments and Policy"):
        assert not proposal_is_oppositional(title), title
