"""marvin#1054: MARVIN's unified palette (marvin.json) — consolidated from wezterm.json, dashboard tokens, and boot sequence."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import contrast  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PALETTE = json.loads((REPO / "config" / "palette" / "marvin.json").read_text())


def test_palette_passes_accessibility_check():
    """Every colour pair in the palette must pass the WCAG accessibility rule (marvin#1062)."""
    result = contrast.check(PALETTE)
    assert result["ok"], f"Palette accessibility check failed: {result['failures']}"


def test_no_pair_uses_old_background():
    """All pairs must use #000 as background, not the old #0f1117 or #05040A."""
    old_backgrounds = {"#0f1117", "#05040A"}
    for pair in PALETTE.get("pairs", []):
        bg = pair.get("bg", "").lower() if "opacity" not in pair else None
        if bg:
            assert bg not in old_backgrounds, f"Pair '{pair.get('what')}' uses old background {bg}"


def test_dashboard_roles_pass_7_to_1():
    """The dashboard's dim-label and number-colour tokens must pass 7:1 contrast against #000."""
    dim_label = PALETTE.get("colours", {}).get("dim-label")
    number_colour = PALETTE.get("colours", {}).get("number-colour")

    if dim_label:
        ratio = contrast.ratio(dim_label, "#000")
        assert ratio >= 7.0, f"dim-label ({dim_label}) has {ratio:.1f}:1 contrast against #000, need 7:1"

    if number_colour:
        ratio = contrast.ratio(number_colour, "#000")
        assert ratio >= 7.0, f"number-colour ({number_colour}) has {ratio:.1f}:1 contrast against #000, need 7:1"


def test_palette_has_all_required_tokens():
    """The palette must have semantic colour roles and typography metadata."""
    assert "colours" in PALETTE, "Missing 'colours' object for semantic roles"
    assert "type" in PALETTE, "Missing 'type' field for font family"
    assert "terminal" in PALETTE, "Missing 'terminal' object for WezTerm colors"
    assert "spacing" in PALETTE, "Missing 'spacing' for layout scale"
    assert "radius" in PALETTE, "Missing 'radius' for corner rounding"

    colours = PALETTE.get("colours", {})
    for key in ["background", "amber", "ok", "error", "orange", "dim-label", "number-colour"]:
        assert key in colours, f"Missing semantic colour role: {key}"
