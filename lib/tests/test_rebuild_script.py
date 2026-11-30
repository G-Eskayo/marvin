"""dashboard/scripts/rebuild_and_install.sh must install dependencies before building.

Found 2026-10-02: the laptop's dashboard app was a month stale because it is only
ever rebuilt where a merge happened, and a manual rebuild there then FAILED with
"Rollup failed to resolve import react-markdown" -- a dependency added on 2026-10-01
that the laptop's node_modules never received, because the script went straight to
`npm run build:mac`. A rebuild must not assume node_modules is current.
"""
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "dashboard" / "scripts" / "rebuild_and_install.sh"


def test_installs_dependencies_before_building():
    text = SCRIPT.read_text()
    assert "npm install" in text or "npm ci" in text
    install_at = min(i for i in (text.find("npm install"), text.find("npm ci")) if i != -1)
    assert install_at < text.index("npm run build:mac")


def test_installing_is_quiet_about_audit_and_funding_noise():
    assert "--no-audit" in SCRIPT.read_text()


# #442 rename to MARVIN and #443 failure-only backoff
def test_installs_MARVIN_app_and_removes_the_old_MARVIN_Metrics_app():
    text = SCRIPT.read_text()
    assert 'APP_NAME="MARVIN.app"' in text
    assert "MARVIN Metrics.app" in text            # the legacy copy is handled...
    assert 'rm -rf "$LEGACY_DEST"' in text         # ...by removing it after the new one is in place
    assert text.index('rm -rf "$LEGACY_DEST"') > text.index('installing to $DEST')


def test_quits_whichever_name_is_running_before_replacing_it():
    text = SCRIPT.read_text()
    assert 'quit app "MARVIN"' in text and 'quit app "MARVIN Metrics"' in text


def test_a_failed_build_is_marked_and_a_successful_one_clears_the_mark():
    text = SCRIPT.read_text()
    assert "dashboard-rebuild-failed" in text
    on_error = text[text.index("on_error()"):text.index("trap ")]
    assert "dashboard-rebuild-failed" in on_error  # written on failure
    assert text.rindex("dashboard-rebuild-failed") > text.index("installing to $DEST")  # cleared after a good install


def test_electron_builder_never_tries_to_publish_auto_update_files():
    # 2026-10-15: every signed build crashed after making the app ("Cannot read properties of null (reading 'channel')",
    # plus the "Cannot cleanup" seen since at least 10-14) because electron-builder tried to write auto-update files
    # with no publish target. The install then fell back to an ad-hoc signature, which can cost macOS permissions.
    # MARVIN updates itself by rebuilding (dashboard_rebuild.py), never through electron-builder's updater.
    import json
    pkg = json.loads((SCRIPT.parents[1] / "package.json").read_text())
    assert "publish" in pkg["build"] and pkg["build"]["publish"] is None


def test_staged_bundle_is_created_before_checking_if_app_is_running():
    # Defect 1: when app is running, we must copy $SRC to $DEST.new before writing the sentinel,
    # otherwise nothing is staged and the update is never applied.
    text = SCRIPT.read_text()
    # Find where $DEST.new is created
    copy_at = text.index('cp -R "$SRC" "$DEST.new"')
    # Find where app is checked
    running_check_at = text.index('pgrep -f "$DEST/Contents/MacOS"')
    assert copy_at < running_check_at, "Must copy $SRC to $DEST.new BEFORE checking if app is running"


def test_atomic_swap_removes_old_app_completely():
    # Defect 2: mv "$DEST.new" "$DEST" moves the new app INSIDE the old one when $DEST already exists as a dir.
    # The fix removes $DEST first, then moves $DEST.new into its place atomically.
    text = SCRIPT.read_text()
    # In the "app not running" branch, find the swap sequence (between "# App not running" and "if [ -d "$LEGACY_DEST" ]")
    app_not_running_start = text.index("# App not running")
    app_not_running_end = text.index('if [ -d "$LEGACY_DEST"', app_not_running_start)
    app_not_running_section = text[app_not_running_start:app_not_running_end]
    # Must remove old $DEST before moving new one into place
    assert 'rm -rf "$DEST"' in app_not_running_section, "Must have rm -rf $DEST in the app-not-running branch"
    swap_rm_at = app_not_running_section.index('rm -rf "$DEST"')
    swap_mv_at = app_not_running_section.index('mv "$DEST.new" "$DEST"')
    assert swap_rm_at < swap_mv_at, "Must rm -rf $DEST BEFORE mv $DEST.new $DEST to ensure atomic swap"


def test_update_sentinel_includes_staged_timestamp():
    # The rebuild script must write both sha and stagedAt so the app can recognize stale sentinels
    text = SCRIPT.read_text()
    assert 'STAGED_AT=$(date +%s)' in text
    assert '"stagedAt": %d' in text or '"stagedAt":%d' in text
