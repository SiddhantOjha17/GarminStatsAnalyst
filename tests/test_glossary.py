"""The "i" popovers: every id used by the UI exists, entries are well-formed, and the numbers in the text come
from the same constants the analysis uses (so the explanations cannot drift from the behaviour)."""
import re
from pathlib import Path

import pytest

from app import glossary
from app.analytics import constants as C
from app.analytics import insights, load as load_mod

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


def test_every_entry_is_complete_and_short_enough():
    g = glossary.get_glossary()
    assert len(g) >= 60
    for gid, e in g.items():
        assert e["title"] and e["meaning"] and e["read"], gid
        assert "{" not in "".join(e.values()) and "}" not in "".join(e.values()), f"unrendered placeholder in {gid}"
        visible = len((e["meaning"] + " " + e["read"]).split())
        assert visible <= 80, f"{gid}: always-visible text is {visible} words, keep it scannable"


def test_unknown_constant_in_text_fails_loudly(monkeypatch):
    monkeypatch.setattr(glossary, "_ENTRIES", [("x", "T", "uses {NOT_A_CONSTANT}", "r", "", "")])
    with pytest.raises(KeyError):
        glossary.get_glossary()


def test_ui_only_references_ids_that_exist():
    ids = set(glossary.get_glossary())
    used = set()
    for f in SRC.rglob("*.tsx"):
        used |= set(re.findall(r'<Info\s+id="([a-z0-9_]+)"', f.read_text()))
    map_file = SRC / "infoIds.ts"
    if map_file.exists():
        used |= set(re.findall(r':\s*"([a-z0-9_]+)"', map_file.read_text()))
    assert used, "no <Info> usages found: frontend not wired up"
    assert not (used - ids), f"UI references unknown glossary ids: {sorted(used - ids)}"
    assert len(used) >= 45, f"expected broad coverage, only {len(used)} distinct ids are used"


def test_numbers_in_the_text_follow_the_constants(monkeypatch):
    assert "0.8–1.3" in glossary.get_glossary()["acwr"]["read"]
    monkeypatch.setattr(C, "ACWR_LOW", 0.7)
    monkeypatch.setattr(C, "ACWR_HIGH", 1.4)
    assert "0.7–1.4" in glossary.get_glossary()["acwr"]["read"]


def test_analysis_behaviour_follows_the_same_constants(monkeypatch):
    """Lowering ACWR_HIGH must change what the insight engine flags: proof the constants are the real thresholds."""
    import pandas as pd
    df = pd.DataFrame({"x": [1.0]})
    monkeypatch.setattr(load_mod, "load_status", lambda d: {"acwr": 1.18})
    monkeypatch.setattr(load_mod, "intensity_distribution", lambda d: None)
    assert not [i for i in insights.load_insights(df) if "ramping" in i.title]
    monkeypatch.setattr(C, "ACWR_HIGH", 1.1)
    assert [i for i in insights.load_insights(df) if "ramping" in i.title]
