#!/usr/bin/env python3
"""Does the dashboard's preview of an element look like the element on the live dev site?

The Templates tab renders the generalized element with the dashboard's own preview document; the library records the
element's look and geometry as captured from the live site. This renders the former exactly as the dashboard does,
measures it, and compares it with the latter, so a preview that has drifted from the site is a failing check, not
something Gil notices by eye.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portfolio_elements as pe  # noqa: E402
import portfolio_templates as pt  # noqa: E402

DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"
# how the Templates tab frames each element (see Specimen in PortfolioHub.jsx)
FRAMING = {"project-card": {"context": "grid", "width": 760, "wide": False}}
CHROME_WIDTHS = {"site-header": None, "page-title-bar": None, "site-footer": None, "hub-sidebar": 260, "other-projects": 760}
CHROME_DIR = Path.home() / ".claude" / "portfolio" / "inventory" / "chrome"


def framing_for(element_id: str) -> dict:
    if element_id in FRAMING:
        return FRAMING[element_id]
    if element_id == "other-projects":    # lives INSIDE the page content (a mount in the page body), so it takes the page context
        return {"context": "page", "wide": True, "width": CHROME_WIDTHS[element_id]}
    if element_id in CHROME_WIDTHS:       # parts that sit around the page, outside <main>
        return {"context": "chrome", "wide": True, "width": CHROME_WIDTHS[element_id]}
    return {"context": "page", "width": 340, "wide": False}


def preview_html(element_id: str, project: Path) -> str:
    """What the dashboard puts in the frame: the template's specimen when the element has a template, otherwise the part as
    captured from the live site (the same thing the Templates tab shows for the parts around every page)."""
    try:
        specimen = pt.specimen(element_id, project / "templates")
    except Exception:
        specimen = {"ok": False}
    if specimen.get("ok"):
        return specimen["html"]
    captured = CHROME_DIR / f"{element_id}.html"
    if captured.exists():
        return captured.read_text()
    raise RuntimeError(f"nothing to preview for {element_id!r}")
FRAME_WIDTH = 1100          # the preview iframe is page-wide in the dashboard, so the theme's desktop styles apply


DRIFT_DIRS = ("other-projects",)    # the card's template, stylesheet and script: what every card preview depends on


def _fetch(url: str) -> bytes | None:
    import urllib.request
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.read()
    except OSError:
        return None


def dev_site_drift(dev_html: Path, base: str = pe.BASE, fetch=_fetch) -> list[str]:
    """Files the pipeline synced to the dev site's folder that the site does NOT serve as synced (empty = in step).

    The dev WordPress container must be mounted on that folder (~/portfolio-dev/wordpress/html via compose.local.yml).
    Started without the override it serves the repo's own stale wordpress/html, every sync lands where nobody reads it,
    and parity fails on a dozen properties with no hint why (marvin#585). Cost: one GET per file in DRIFT_DIRS."""
    drift = []
    for d in DRIFT_DIRS:
        folder = Path(dev_html) / "wp-content" / d
        if not folder.is_dir():
            continue
        for f in sorted(p for p in folder.iterdir() if p.is_file()):
            rel = f"wp-content/{d}/{f.name}"
            if fetch(f"{base.rstrip('/')}/{rel}") != f.read_bytes():
                drift.append(f"the dev site does not serve {rel} as synced to {dev_html}: its WordPress container is mounted on "
                             f"another folder (restart it with the portfolio repo's bin/dev-up.sh)")
    return drift


# What styles the pages, under wp-content: a change here after a capture changes how every element looks (marvin#1047).
STYLE_DIRS = ("other-projects", "brand", "mu-plugins", "themes", "fonts", "longform")
CLOCK_SKEW_S = 60          # a restyle within a minute before the capture counts as after it: clocks differ (marvin#1698)


def restyled_since_capture(element: dict, dev_html: Path, dirs=STYLE_DIRS) -> list[str]:
    """One line naming the newest styling file the dev site's folder changed AFTER this element was captured, or [].

    Found 2026-11-03: the dev site served an in-progress redesign deployed after the capture. It served the synced folder,
    so dev_site_drift said nothing and parity listed a dozen differences with no cause. Cost: one stat per file in dirs."""
    from datetime import datetime, timezone
    try:
        captured = datetime.fromisoformat(str(element.get("captured_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return []
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=timezone.utc)
    newest = None
    for d in dirs:
        root = Path(dev_html) / "wp-content" / d
        if not root.is_dir():
            continue
        for f in root.rglob("*"):
            if f.is_file() and (newest is None or f.stat().st_mtime > newest[0]):
                newest = (f.stat().st_mtime, f)
    if newest is None or newest[0] <= captured.timestamp() - CLOCK_SKEW_S:
        return []
    rel = newest[1].relative_to(Path(dev_html)).as_posix()
    at = datetime.fromtimestamp(newest[0], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return [f"the dev site was restyled after this element was captured ({captured:%Y-%m-%d %H:%M} UTC; newest: {rel} at "
            f"{at}): it may be serving another design or branch. Put the dev site back on the portfolio repo's main, or "
            f"re-capture the elements from the design it now serves"]


def compare(element: dict, instance: dict) -> list[str]:
    """Differences between the captured element and a measured preview (empty = they match)."""
    diffs = []
    for part, want in (element.get("look") or {}).items():
        have = (instance.get("look") or {}).get(part) or {}
        for prop, value in (want or {}).items():
            if have.get(prop) != value:
                diffs.append(f"{part}.{prop}: site {value!r}, preview {have.get(prop)!r}")
    want_geo, geo = element.get("geometry"), instance.get("geometry")
    if want_geo and not pe.geometry_matches(want_geo, geo):
        diffs.append(f"geometry: site {want_geo}, preview {geo}")
    return diffs


_FONT_JS = """async (spec) => {
  await Promise.all(spec.map(s => document.fonts.load(s).catch(() => null)));
  return spec.filter(s => !document.fonts.check(s));
}"""


def unloaded_fonts(frame, element: dict) -> list[str]:
    """A computed font-family only NAMES the font; if the web font failed to load (cross-origin, blocked) the browser
    silently draws Arial. Check that each text font the element uses actually loaded in the preview."""
    specs = []
    for part in (element.get("look") or {}).values():
        if part and part.get("fontFamily"):
            family = part["fontFamily"].split(",")[0].strip()
            specs.append(f'{part.get("fontWeight", "400")} {part.get("fontSize", "16px")} {family}')
    bad = frame.evaluate(_FONT_JS, sorted(set(specs)))
    return [f"font did not load in the preview: {b}" for b in bad]


def preview_document(html: str, framing: dict) -> str:
    r = subprocess.run(["node", str(DASHBOARD / "scripts" / "render_preview.mjs")], input=json.dumps({"html": html, **framing}),
                       capture_output=True, text=True, timeout=60, cwd=str(DASHBOARD))
    if r.returncode != 0:
        raise RuntimeError(f"could not build the preview document: {r.stderr[-300:]}")
    return r.stdout


def explain(diffs: list[str], element: dict, dev_html: Path, base: str = pe.BASE, fetch=None) -> tuple[list[str], bool]:
    """(differences with their cause first, stale). stale is True when the differences are explained by the site, not by
    the preview: the site serves other files, the capture has no usable time, or the site was restyled after the capture.
    A stale result asks for a recapture; only differences against a capture newer than every restyle are real drift
    (marvin#1698: a 2026-10-05 capture turned every local suite red once the longform CSS changed)."""
    if not diffs:
        return [], False
    from datetime import datetime
    cause = dev_site_drift(dev_html, base, **({"fetch": fetch} if fetch else {}))
    if not cause:
        try:
            datetime.fromisoformat(str(element.get("captured_at") or "").replace("Z", "+00:00"))
        except ValueError:
            cause = ["this element has no capture time, so the differences can't be told from a restyle: re-capture it"]
    cause = cause or restyled_since_capture(element, dev_html)
    return cause + diffs, bool(cause)


def stale_captures(project: Path, dev_html: Path) -> list[str]:
    """Ids of captured elements whose capture is older than the dev site's last restyle (or has no time)."""
    from datetime import datetime
    out = []
    for f in sorted((Path(project) / "templates" / "elements").glob("*.json")):
        try:
            element = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(element, dict):
            continue
        try:
            datetime.fromisoformat(str(element.get("captured_at") or "").replace("Z", "+00:00"))
            stale = bool(restyled_since_capture(element, dev_html))
        except ValueError:
            stale = True
        if stale:
            out.append(f.stem)
    return out


def check_capture_fresh(project: Path | None = None, dev_html: Path | None = None) -> dict:
    """Health row: the portfolio's captured elements are newer than the dev site's last restyle (marvin#1698). Yellow
    names the stale ones once, instead of the parity test failing every suite run on every Mac that runs the dev site."""
    import health_checks as hc
    cid, label = "portfolio:capture-fresh", "Portfolio element captures match the dev site"
    if project is None or dev_html is None:
        import portfolio_apply as pa
        project = project or pe.PROJECT
        dev_html = dev_html or pa.DEV_HTML
    if not (Path(project) / "templates" / "elements").is_dir() or not (Path(dev_html) / "wp-content").is_dir():
        return hc._result(cid, label, "green", "nothing to compare: no dev site or no captured elements on this Mac")
    stale = stale_captures(project, dev_html)
    if not stale:
        return hc._result(cid, label, "green", "every captured element is newer than the dev site's last restyle", 0)
    return hc._result(cid, label, "yellow", f"{len(stale)} capture(s) older than the dev site's last restyle: "
                      f"{', '.join(stale)}. Re-capture them (lib/portfolio_elements.py) so parity can check them again", len(stale))


def verify(element_id: str = "project-card", base: str = pe.BASE, project: Path = pe.PROJECT) -> dict:
    from playwright.sync_api import sync_playwright
    element = json.loads((Path(project) / "templates" / "elements" / f"{element_id}.json").read_text())
    doc = preview_document(preview_html(element_id, project), framing_for(element_id))

    def cors(route):                     # the dashboard adds this header to dev-site responses (electron/main/dev_site_cors.js)
        response = route.fetch()
        route.fulfill(response=response, headers={**response.headers, "access-control-allow-origin": "*"})

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1300, "height": 900})
        page.route(base + "/**", cors)
        page.set_content(f"<iframe id='f' style='width:{FRAME_WIDTH}px;height:700px;border:0'></iframe>")
        page.evaluate("(d) => { document.getElementById('f').srcdoc = d }", doc)
        page.wait_for_timeout(2500)
        frame = next(f for f in page.frames if f != page.main_frame)
        instances = pe.page_instances(frame, pe.ELEMENTS[element_id])
        font_diffs = unloaded_fonts(frame, element)
        browser.close()
    if not instances:
        return {"ok": False, "element": element_id, "differences": ["the element does not appear in the preview at all"]}
    diffs = []
    for i, inst in enumerate(instances):          # EVERY sample must match the element, and so each other
        diffs += [(f"sample {i + 1}: " if len(instances) > 1 else "") + d for d in compare(element, inst)]
    geos = [i["geometry"] for i in instances if i.get("geometry")]
    if geos and not all(pe.geometry_matches({k: v for k, v in geos[0].items() if k != 'photoWidth'}, g) for g in geos):
        diffs.append(f"samples differ in size from each other: {geos}")
    diffs += font_diffs
    import portfolio_apply as pa      # say WHY first when the site itself is serving other or newer files
    diffs, stale = explain(diffs, element, pa.DEV_HTML, base)
    return {"ok": not diffs, "stale": stale, "element": element_id, "differences": diffs}


def main() -> None:
    out = verify(sys.argv[1] if len(sys.argv) > 1 else "project-card")
    print(json.dumps(out))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
