"""The yearly-trust tools are reachable from the one `glasshouse` command and
pass their arguments through unchanged to the module's own main()."""
import pytest

from glasshouse import cli


@pytest.mark.parametrize("argv, module", [
    (["audit", "summary", "--dir", "x"], "audit"),
    (["explore", "--release", "r", "--out", "o"], "explorer"),
    (["desk", "sheet", "--all"], "desk_sheet"),
])
def test_passthrough_calls_module_main_with_remaining_args(monkeypatch, argv, module):
    import importlib
    mod = importlib.import_module(f"glasshouse.{module}")
    seen = {}
    monkeypatch.setattr(mod, "main", lambda a=None: seen.setdefault("argv", a) and 0)
    cli.main(argv)
    expected = argv[2:] if module == "desk_sheet" else argv[1:]
    assert seen["argv"] == expected
