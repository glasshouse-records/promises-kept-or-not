"""Number words and figures inside a proper name are not uncited quantities."""
import sqlite3

from glasshouse import desk


class _Eng:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    db.execute("INSERT INTO meta VALUES ('built_at','t')")
    _names = {"jh": "Janus Henderson Investors"}

    def series_names(self):
        return {"S1": ("Janus Henderson Forty Fund", "jh"),
                "S2": ("Vanguard S&P 500 Index Fund", "vg")}


def _problems(body):
    body = body.replace(".", " [c1].", 1)      # a cited paragraph, so figures are checked
    d = {"headline": "H", "standfirst": "S", "body": body, "claims": [], "limitations": []}
    return [p for p in desk.verify(d, _Eng())["problems"]
            if "number written" in p or "figure" in p]


def test_number_word_in_a_fund_name_is_not_a_quantity():
    assert _problems("Janus Henderson Forty Fund voted FOR.") == []
    assert _problems("janus  henderson FORTY fund voted FOR.") == []


def test_number_word_outside_the_name_still_counts():
    assert _problems("Forty funds voted FOR.")
    assert _problems("Janus Henderson Forty Fund and forty funds voted FOR.")


def test_figure_in_a_fund_name_is_exempt_but_other_figures_are_not():
    assert _problems("The Vanguard S&P 500 Index Fund voted FOR.") == []
    assert _problems("The Vanguard S&P 500 Index Fund cast 500 ballots.")
