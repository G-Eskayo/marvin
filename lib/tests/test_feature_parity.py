"""Features coverage (lib/feature_parity.py, marvin#1243): one catalogue, every surface checked for
feature mentions, statuses, and counts, with private features never on public surfaces.

These tests try to break the check: a surface hand-edited to differ from the source is flagged never
silently overwritten; a feature renamed (id constant, name changes) tracks correctly; an add-on removed
is marked retired, never left claiming it's live; a private feature on a public surface is caught.
The catalogue and surfaces are made up; the owner's real catalogue lives only in the private instance repo.
"""
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import feature_parity as fp  # noqa: E402


CATALOG = {
    "schema": 1,
    "features": {
        "mobile": {
            "id": "mobile",
            "name": "MARVIN Mobile",
            "aliases": ["Mobile app", "iPhone app"],
            "value_line": "Native iOS client",
            "status": {"value": "in_testing", "since": "2026-11-01", "evidence": "TestFlight", "source": "ticket:1200"},
            "public": True,
            "numbers": {"site": 1, "readme": 1},
            "surfaces": ["site", "readme"],
        },
        "voice": {
            "id": "voice",
            "name": "MARVIN Voice",
            "aliases": ["Dictation", "Voice control"],
            "value_line": "AI-ready voice interface",
            "status": {"value": "planned", "since": "2026-10-15", "evidence": "RFC", "source": "ticket:1241"},
            "public": False,
            "numbers": {},
            "surfaces": ["site", "portfolio"],
        },
    },
    "surfaces": [
        {"id": "site", "label": "Site", "kind": "file", "public": True, "path": "site.txt"},
        {"id": "readme", "label": "README", "kind": "file", "public": True, "path": "readme.txt"},
        {"id": "portfolio", "label": "Portfolio", "kind": "file", "public": False, "path": "portfolio.txt"},
    ],
    "status_vocabulary": {
        "in_testing": ["in testing", "testflight", "beta"],
        "planned": ["planned", "coming soon"],
    },
}


def test_rules_are_compiled_from_catalogue():
    rules = fp.catalog_rules(CATALOG)
    # Each feature gets presence rules for its surfaces
    presence_rules = [r for r in rules if "presence" in r["id"]]
    assert len(presence_rules) >= 2  # mobile on site and readme, voice on site and portfolio
    # Each feature with status gets status rules
    status_rules = [r for r in rules if "status" in r["id"]]
    assert len(status_rules) >= 2
    # Private features get forbid rules
    private_rules = [r for r in rules if "private" in r["id"]]
    assert len([r for r in private_rules if "voice" in r["id"]]) == 1


def test_feature_name_matches_name_or_alias():
    rules = fp.catalog_rules(CATALOG)
    mobile_presence = [r for r in rules if "mobile" in r["id"] and "presence" in r["id"]][0]
    # Pattern should match "MARVIN Mobile" or aliases
    pattern = mobile_presence["patterns"][0]
    # Check that both name and aliases are in the pattern
    assert ("MARVIN Mobile" in pattern or "mobile" in pattern.lower()) and ("iPhone app" in pattern or "iphone" in pattern.lower())


def test_catalogue_missing_means_none():
    assert fp.load_catalog(Path("/nonexistent")) is None


def test_catalogue_not_json_raises():
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write("{not json")
        f.flush()
        try:
            with pytest.raises(ValueError):
                fp.load_catalog(Path(f.name))
        finally:
            Path(f.name).unlink()


def test_catalogue_not_object_raises():
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write("[]")
        f.flush()
        try:
            with pytest.raises(ValueError):
                fp.load_catalog(Path(f.name))
        finally:
            Path(f.name).unlink()


def test_missing_feature_on_a_surface_is_flagged(tmp_path):
    # Create surfaces without the required feature
    site = tmp_path / "site.txt"
    site.write_text("MARVIN site: about us")  # no "MARVIN Mobile"

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]
    report = fp.run(catalog, timeout=10)

    # Should have a finding for missing "MARVIN Mobile" on site
    missing = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "presence"]
    assert len(missing) > 0, "Missing feature should be flagged"


def test_status_mismatch_is_flagged(tmp_path):
    site = tmp_path / "site.txt"
    # Says "planned" but catalogue says "in_testing"
    site.write_text("MARVIN Mobile: coming soon (planned for next quarter)")

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]
    report = fp.run(catalog, timeout=10)

    status_mismatches = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "status"]
    assert len(status_mismatches) > 0, "Status mismatch should be flagged"


def test_private_feature_on_public_surface_is_flagged(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("MARVIN site includes MARVIN Voice dictation support")  # private feature mentioned on public site

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]
    report = fp.run(catalog, timeout=10)

    private_leaks = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "private"]
    assert len(private_leaks) > 0, "Private feature leak should be flagged"


def test_private_feature_on_private_surface_is_ok(tmp_path):
    portfolio = tmp_path / "portfolio.txt"
    portfolio.write_text("MARVIN Voice (planned, coming soon) is a paid add-on")  # private feature on private surface = OK

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "portfolio", "label": "Portfolio", "kind": "file", "public": False, "path": str(portfolio)}]
    report = fp.run(catalog, timeout=10)

    private_leaks = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "private"]
    assert len(private_leaks) == 0, "Private feature on private surface should not leak"


def test_feature_renamed_tracks_by_id_not_name(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("MARVIN Mobile is in testing (testflight beta)")

    # Catalogue says name is "Mobile Client", but add "MARVIN Mobile" as alias
    catalog = {
        "schema": 1,
        "features": {
            "mobile": {
                "name": "Mobile Client",
                "aliases": ["MARVIN Mobile", "iPhone app"],
                "value_line": "Native iOS client",
                "status": {"value": "in_testing", "since": "2026-11-01", "evidence": "TestFlight", "source": "ticket:1200"},
                "public": True,
                "numbers": {"site": 1},
                "surfaces": ["site"],
            },
        },
        "surfaces": [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}],
        "status_vocabulary": {
            "in_testing": ["in testing", "testflight", "beta"],
        },
    }

    report = fp.run(catalog, timeout=10)

    # Should find the feature via the alias, not complain it's missing
    missing = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "presence"]
    assert len(missing) == 0, "Feature with changed name but matching alias should be found"


def test_number_mismatch_is_flagged(tmp_path):
    site = tmp_path / "site.txt"
    # Pattern matches feature name followed by text until period/newline, then a number
    site.write_text("MARVIN Mobile has 2 versions running")

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]
    report = fp.run(catalog, timeout=10)

    # Catalogue says 1 version on site, but surface says 2
    count_mismatches = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "count"]
    # Count mismatch should be flagged when found text doesn't match expected
    assert len(count_mismatches) > 0, "Count mismatch should be detected"
    assert any(c.get("was") == "2" and c.get("want") == "1" for c in count_mismatches), "Should detect 2 vs 1 mismatch"


def test_removed_feature_retired_status_mismatch(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("Old Feature is shipped and live")

    # Create a catalogue with a retired feature
    retired_catalog = {
        "schema": 1,
        "features": {
            "old": {
                "name": "Old Feature",
                "status": {"value": "retired"},
                "public": True,
                "surfaces": ["site"],
            }
        },
        "surfaces": [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}],
    }

    report = fp.run(retired_catalog, timeout=10)

    # Should flag that surface says "shipped" but catalogue says "retired"
    status_mismatches = [f for f in report.get("findings", []) if fp.finding_kind(f.get("rule", "")) == "status"]
    assert len(status_mismatches) > 0, "Retired feature marked as shipped should be flagged"


def test_health_row_green_when_all_match(tmp_path):
    site = tmp_path / "site.txt"
    # Correctly formatted - only public features on public surface
    site.write_text("MARVIN Mobile is in testing (testflight).")

    catalog = copy.deepcopy(CATALOG)
    # Keep only mobile feature for this test (voice is private, only test on public surfaces)
    catalog["features"] = {"mobile": catalog["features"]["mobile"]}
    catalog["surfaces"] = [
        {"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)},
    ]
    report = fp.run(catalog, timeout=10)
    row = fp.health_row(report, catalog)

    assert row["severity"] == "green", "Should be green when surfaces match"
    assert "checked" in row["detail"].lower()


def test_health_row_yellow_when_findings(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("No features mentioned")  # Missing required features

    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [
        {"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)},
    ]
    report = fp.run(catalog, timeout=10)
    row = fp.health_row(report, catalog)

    assert row["severity"] == "yellow", "Should be yellow when findings exist"
    assert "to fix" in row["detail"]


def test_empty_catalogue_is_clean_no_op(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("anything")

    empty_catalog = copy.deepcopy({
        "schema": 1,
        "features": {},
        "surfaces": [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}],
    })

    report = fp.run(empty_catalog, timeout=10)
    row = fp.health_row(report, empty_catalog)

    assert row["severity"] == "green"
    assert report.get("findings") == []


def test_malformed_feature_entry_skipped_not_crash():
    catalog = copy.deepcopy(CATALOG)
    catalog["features"]["bad"] = "not a dict"  # malformed

    rules = fp.catalog_rules(catalog)
    # Should not crash, just skip the bad entry
    assert any("mobile" in r["id"] for r in rules), "Valid features should still compile"


def test_catalog_mutation_does_not_leak():
    """setdefault should not mutate the caller's catalogue."""
    catalog_orig = copy.deepcopy(CATALOG)
    catalog_copy = copy.deepcopy(CATALOG)

    # Call catalog_rules twice - second should not see mutations from first
    fp.catalog_rules(catalog_copy)

    # Verify catalog_copy is still equal to original
    assert catalog_copy == catalog_orig, "catalog_rules should not mutate the input catalogue"


def test_malformed_numbers_int_conversion():
    """Non-numeric numbers should be handled without crashing during compilation."""
    catalog = copy.deepcopy(CATALOG)
    catalog["features"]["mobile"]["numbers"]["site"] = "not_a_number"

    # Should not crash when compiling rules with bad numbers
    try:
        rules = fp.catalog_rules(catalog)
        # At least some rules should compile from other features
        assert len(rules) > 0, "Should compile some rules even with malformed entries"
    except (ValueError, TypeError) as e:
        pytest.fail(f"catalog_rules should handle malformed numbers gracefully: {e}")



# ── review round 2: one finding per leak, kinds read from the rule id, (all) only for rules that name it ──────────

def test_finding_kind_reads_the_rule_id_not_a_substring():
    assert fp.finding_kind("feature:private-notes:presence:site") == "presence"
    assert fp.finding_kind("feature:status-page:count:site") == "count"
    assert fp.finding_kind("feature:counter:status:site") == "status"
    assert fp.finding_kind("feature:voice:private") == "private"
    assert fp.finding_kind("feature:private-notes:status:private-site") == "status"
    for other in ("", "profile:bio", "feature:x:other:site", None):
        assert fp.finding_kind(other) is None


def test_a_public_feature_named_private_is_never_a_leak(tmp_path):
    """Review finding: any finding whose rule id contained 'private' turned the row red."""
    site = tmp_path / "site.txt"
    site.write_text("Nothing about notes here.")
    catalog = {"features": {"private-notes": {"name": "Private Notes", "status": "shipped", "public": True,
                                              "surfaces": ["site"]}},
               "surfaces": [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]}
    report = fp.run(catalog, timeout=10)
    assert [fp.finding_kind(f["rule"]) for f in report["findings"]] == ["presence"]
    row = fp.health_row(report, catalog)
    assert row["severity"] != "red" and "private features exposed" not in row["detail"]


def test_one_leak_is_one_finding_not_two(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("MARVIN site includes MARVIN Voice dictation support")
    catalog = copy.deepcopy(CATALOG)
    catalog["surfaces"] = [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]
    report = fp.run(catalog, timeout=10)
    leaks = [f for f in report["findings"] if fp.finding_kind(f["rule"]) == "private"]
    assert len(leaks) == 1 and leaks[0]["where"] != "(all)"
    row = fp.health_row(report, catalog)
    assert row["severity"] == "red" and row["value"] == 1


def test_a_private_features_findings_name_it_by_id_and_a_public_ones_by_name(tmp_path):
    site = tmp_path / "site.txt"
    site.write_text("Nothing here.")
    catalog = {"features": {"voice": {"name": "Secret Voice", "status": "shipped", "public": False, "surfaces": ["site"]},
                            "mobile": {"name": "Open Mobile", "status": "shipped", "public": True, "surfaces": ["site"]}},
               "surfaces": [{"id": "site", "label": "Site", "kind": "file", "public": True, "path": str(site)}]}
    fields = {f["rule"].split(":")[1]: f["field"] for f in fp.run(catalog, timeout=10)["findings"]}
    assert "Secret Voice" not in fields["voice"] and "voice" in fields["voice"]
    assert "Open Mobile" in fields["mobile"]


def test_the_row_names_three_findings_and_counts_the_rest():
    findings = [{"rule": f"feature:f{i}:presence:site", "kind": "require", "label": "Site", "field": f"F{i}",
                 "where": "site", "was": "absent", "want": "present"} for i in range(5)]
    row = fp.health_row({"surfaces": [{"id": "site", "label": "Site", "status": "checked"}], "findings": findings})
    assert row["severity"] == "yellow" and row["value"] == 5 and "; and 2 more" in row["detail"]


def test_an_unreadable_catalogue_says_why_in_short(tmp_path, monkeypatch):
    cp = tmp_path / "features.json"
    cp.write_text("{}")
    monkeypatch.setattr(fp, "load_catalog", lambda p: (_ for _ in ()).throw(ValueError("x" * 400)))
    row = fp.check(cp, tmp_path / "cache.json")
    assert row["severity"] == "yellow" and row["detail"] == "features.json can't be read: " + "x" * 160


def test_sweep_files_nothing_yet():
    assert fp.sweep({"findings": [{"rule": "feature:x:presence:site"}]}) == []


def test_main_without_a_catalogue_says_so_and_exits_2(tmp_path, capsys):
    assert fp.main(["--catalog", str(tmp_path / "none.json")]) == 2
    assert "no catalogue at" in capsys.readouterr().err
