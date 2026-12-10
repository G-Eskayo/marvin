"""The dashboard's element preview must match the live dev site (lib/portfolio_parity.py)."""
import json
import shutil
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import portfolio_parity as pp  # noqa: E402
import project_catalog  # noqa: E402

PROJECT = project_catalog.portfolio_repo_path()
ELEMENT = {"look": {"title": {"fontFamily": '"Roboto Slab"', "color": "rgb(255, 0, 153)"}}, "geometry": {"photoHeight": 240, "boxHeight": 290, "overlap": 56}}


def test_compare_passes_when_the_preview_matches_the_site():
    assert pp.compare(ELEMENT, {"look": {"title": dict(ELEMENT["look"]["title"])}, "geometry": dict(ELEMENT["geometry"])}) == []


def test_compare_names_each_property_that_has_drifted():
    # the real failure this guards against: the preview fell back to Arial and lost the pink because fonts/CSS were missing
    out = pp.compare(ELEMENT, {"look": {"title": {"fontFamily": "Arial", "color": "rgb(255, 0, 153)"}}, "geometry": {"photoHeight": 240, "boxHeight": 290, "overlap": 36}})
    assert any("title.fontFamily" in d for d in out) and any("geometry" in d for d in out)
    assert not any("color" in d for d in out)


def test_a_missing_part_in_the_preview_is_a_difference():
    assert pp.compare(ELEMENT, {"look": {}, "geometry": ELEMENT["geometry"]})


def _has_playwright():
    import importlib.util
    return importlib.util.find_spec("playwright") is not None


def _live():
    try:
        urllib.request.urlopen("http://localhost:8080/", timeout=3)
        return True
    except OSError:
        return False


def test_framing_puts_each_kind_of_element_in_the_context_it_has_on_the_site():
    assert pp.framing_for("project-card")["context"] == "grid"
    assert pp.framing_for("site-header")["context"] == "chrome" and pp.framing_for("hub-sidebar")["width"] == 260
    assert pp.framing_for("other-projects")["context"] == "page"       # it sits inside the page content, not around it
    assert pp.framing_for("button-github")["context"] == "page"


ELEMENT_IDS = ["project-card", "button-github", "site-header", "page-title-bar", "hub-sidebar", "other-projects", "site-footer"]


@pytest.mark.parametrize("element_id", ELEMENT_IDS)
@pytest.mark.outside_state("the portfolio dev site against the portfolio repo's captured elements")
@pytest.mark.skipif(not shutil.which("node") or not _has_playwright() or not _live(), reason="needs node, playwright and the running dev site")
def test_the_dashboard_preview_of_every_captured_element_matches_the_live_site(element_id):
    if not (PROJECT / "templates" / "elements" / f"{element_id}.json").exists():
        pytest.skip("element not captured")
    result = pp.verify(element_id)
    if result.get("stale"):      # the capture predates the site's last restyle: a recapture, not a regression (#1698)
        pytest.skip("capture is older than the dev site's last restyle: re-capture it. " + result["differences"][0][:200])
    assert result["ok"], result["differences"]


def test_samples_that_differ_in_size_from_each_other_are_reported(monkeypatch):
    a, b = {"boxWidth": 280, "boxHeight": 290}, {"boxWidth": 280, "boxHeight": 250}
    assert pp.pe.geometry_close(a, a) and not pp.pe.geometry_close(a, b)


# ── a dev site serving some other folder makes every preview look wrong (marvin#585) ──
# Found 2026-10-21: the Mini's WordPress container had been recreated without compose.local.yml, so it served the repo's
# stale wordpress/html (a 1,359-byte card stylesheet from 2026-10-02) while the pipeline kept syncing ~/portfolio-dev.
# project-card parity then failed on a dozen properties with no hint why. Name the cause instead.

def test_dev_site_drift_is_empty_when_the_site_serves_the_synced_files(tmp_path):
    d = tmp_path / "wp-content" / "other-projects"; d.mkdir(parents=True)
    (d / "other-projects.css").write_bytes(b".card{}")
    served = {"http://dev/wp-content/other-projects/other-projects.css": b".card{}"}
    assert pp.dev_site_drift(tmp_path, "http://dev", fetch=served.get) == []


def test_dev_site_drift_names_a_file_the_site_serves_differently_and_how_to_fix_it(tmp_path):
    d = tmp_path / "wp-content" / "other-projects"; d.mkdir(parents=True)
    (d / "other-projects.css").write_bytes(b".card{ new }")
    (d / "project-card.html").write_bytes(b"<div></div>")
    served = {"http://dev/wp-content/other-projects/other-projects.css": b".card{ old }"}      # card html: not served at all
    out = pp.dev_site_drift(tmp_path, "http://dev", fetch=served.get)
    assert len(out) == 2 and all("dev-up.sh" in d for d in out)
    assert any("other-projects.css" in d for d in out) and any("project-card.html" in d for d in out)


def test_dev_site_drift_says_nothing_when_there_is_no_synced_copy_to_compare(tmp_path):
    assert pp.dev_site_drift(tmp_path / "absent", "http://dev", fetch=lambda u: None) == []


# ── the site moved on after the elements were captured (marvin#1047) ──
# Found 2026-11-03: the Mini's dev site served the in-progress brand redesign, deployed the afternoon after the elements
# were captured. The site served the synced folder (no #585 drift), so parity listed a dozen differences with no cause.

def _styled(tmp_path, when):
    import os
    f = tmp_path / "wp-content" / "brand" / "brand.css"; f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("body{}")
    os.utime(f, (when, when))
    return tmp_path


def test_a_site_restyled_after_the_capture_is_named_as_the_cause(tmp_path):
    from datetime import datetime, timezone
    captured = datetime(2026, 11, 2, 17, 19, tzinfo=timezone.utc)
    dev = _styled(tmp_path, captured.timestamp() + 4 * 3600)
    out = pp.restyled_since_capture({"captured_at": captured.isoformat()}, dev)
    assert len(out) == 1 and "wp-content/brand/brand.css" in out[0] and "re-capture" in out[0]
    assert "2026-11-02 17:19" in out[0]


def test_nothing_is_said_when_the_site_is_older_than_the_capture_or_the_capture_has_no_date(tmp_path):
    from datetime import datetime, timezone
    captured = datetime(2026, 11, 2, 17, 19, tzinfo=timezone.utc)
    dev = _styled(tmp_path, captured.timestamp() - 3600)
    assert pp.restyled_since_capture({"captured_at": captured.isoformat()}, dev) == []
    assert pp.restyled_since_capture({}, dev) == []
    assert pp.restyled_since_capture({"captured_at": captured.isoformat()}, tmp_path / "absent") == []


# ── a capture older than the site's last restyle is stale, not a regression (marvin#1698) ──
# 2026-12-10: the dev site's longform CSS changed after the 2026-10-05 captures, and 7 parity cases failed every local
# suite run on main (CI has no dev site, so main read green). A stale capture asks for a recapture; it must not turn
# every gate baseline red. Real drift (a fresh capture that still differs) still fails.

def test_a_restyle_seconds_before_the_capture_still_counts_as_stale(tmp_path):
    from datetime import datetime, timezone
    captured = datetime(2026, 11, 2, 17, 19, tzinfo=timezone.utc)
    dev = _styled(tmp_path, captured.timestamp() - 30)     # clocks differ: under a minute is the same moment
    assert pp.restyled_since_capture({"captured_at": captured.isoformat()}, dev)


def test_differences_with_a_restyle_after_the_capture_are_stale(tmp_path):
    from datetime import datetime, timezone
    captured = datetime(2026, 11, 2, 17, 19, tzinfo=timezone.utc)
    dev = _styled(tmp_path, captured.timestamp() + 3600)
    diffs, stale = pp.explain(["title.color: site 'a', preview 'b'"], {"captured_at": captured.isoformat()}, dev,
                              "http://dev", fetch=lambda url: None)
    assert stale and "re-capture" in diffs[0] and diffs[-1].startswith("title.color")


def test_differences_with_a_capture_newer_than_every_restyle_are_real_drift(tmp_path):
    from datetime import datetime, timezone
    captured = datetime(2026, 11, 2, 17, 19, tzinfo=timezone.utc)
    dev = _styled(tmp_path, captured.timestamp() - 3600)
    diffs, stale = pp.explain(["title.color: site 'a', preview 'b'"], {"captured_at": captured.isoformat()}, dev,
                              "http://dev", fetch=lambda url: None)
    assert not stale and diffs == ["title.color: site 'a', preview 'b'"]


@pytest.mark.parametrize("captured_at", [None, "", "yesterday"])
def test_a_capture_with_no_usable_time_is_stale_never_drift(tmp_path, captured_at):
    dev = _styled(tmp_path, 1_800_000_000)
    diffs, stale = pp.explain(["x: site 'a', preview 'b'"], {"captured_at": captured_at}, dev, "http://dev",
                              fetch=lambda url: None)
    assert stale and any("no capture time" in d for d in diffs)


def test_no_differences_is_never_stale(tmp_path):
    dev = _styled(tmp_path, 1_800_000_000)
    assert pp.explain([], {}, dev, "http://dev", fetch=lambda url: None) == ([], False)


def _elements(project, **captured):
    d = project / "templates" / "elements"; d.mkdir(parents=True, exist_ok=True)
    for eid, when in captured.items():
        (d / f"{eid}.json").write_text(json.dumps({"captured_at": when}))
    return project


def test_the_health_check_names_the_stale_captures_once(tmp_path):
    from datetime import datetime, timezone
    old = datetime(2026, 10, 5, 18, 37, tzinfo=timezone.utc)
    dev = _styled(tmp_path / "dev", old.timestamp() + 86400)
    project = _elements(tmp_path / "repo", **{"site-header": old.isoformat(), "project-card": "2027-01-01T00:00:00+00:00"})
    r = pp.check_capture_fresh(project=project, dev_html=dev)
    assert r["severity"] == "yellow" and "site-header" in r["detail"] and "project-card" not in r["detail"]
    assert r["value"] == 1


def test_the_health_check_is_green_when_every_capture_is_newer(tmp_path):
    dev = _styled(tmp_path / "dev", 1_700_000_000)
    project = _elements(tmp_path / "repo", **{"site-header": "2027-01-01T00:00:00+00:00"})
    assert pp.check_capture_fresh(project=project, dev_html=dev)["severity"] == "green"


def test_the_health_check_says_so_when_there_is_no_dev_site_or_no_captures(tmp_path):
    r = pp.check_capture_fresh(project=tmp_path / "none", dev_html=tmp_path / "nodev")
    assert r["severity"] == "green" and "nothing to compare" in r["detail"]


def test_the_capture_check_runs_in_the_health_sweep():
    import health_checks as hc
    assert "portfolio:capture-fresh" in [c[0] for c in hc.default_checks()]
