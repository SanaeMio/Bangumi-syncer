"""还原点 UI 静态契约测试。"""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (_REPO_ROOT / rel).read_text(encoding="utf-8")


def test_config_page_has_restore_point_buttons_and_keeps_advanced_toggle():
    html = _read("templates/config.html")
    assert "showExportRestorePointModal()" in html
    assert "showImportRestorePointModal()" in html
    assert "导出还原点" in html
    assert "导入还原点" in html
    assert 'id="config-show-advanced"' in html
    assert "config-advanced-collapse" in _read("templates/config/_advanced.html")
    assert "backupConfig()" not in html
    assert "showRestoreModal()" not in html
    assert "restoreConfigModal" not in html
    assert "cleanupBackupModal" not in html
    assert "config/_restore_point_modal.html" in html
    assert "config/restore-point.js" in html


def test_restore_point_modal_markup_contract():
    modal = _read("templates/config/_restore_point_modal.html")
    assert 'id="restorePointModal"' in modal
    assert 'aria-labelledby="restorePointModalTitle"' in modal
    for view_id in (
        "rp-export-view",
        "rp-import-view",
        "rp-preview-view",
        "rp-progress-view",
        "rp-success-view",
    ):
        assert f'id="{view_id}"' in modal
    assert 'id="rp-export-confirm"' in modal
    assert 'id="rp-dropzone"' in modal
    assert 'id="rp-import-confirm"' in modal
    assert 'id="rp-success-continue"' in modal


def test_restore_point_js_covers_prefs_upload_restore_and_escapes():
    js = _read("static/js/config/restore-point.js")
    for needle in (
        "app-theme",
        "app-color",
        "app-sidebar",
        "app-config-show-advanced",
        "app-dashboard-cards",
        "/api/config/restore-point/summary",
        "/api/config/restore-point/export",
        "/api/config/restore-point/inspect",
        "/api/config/restore-point/import/",
        "XMLHttpRequest",
        "startViewTransition",
        "escapeText",
        "prefersReducedMotion",
        "markRestartRequiredFields",
    ):
        assert needle in js, needle
    # 不残留旧备份/恢复逻辑
    assert "backupConfig" not in js
    assert "showRestoreModal" not in js
    assert "preview.innerHTML" not in js


def test_restore_point_css_has_animation_and_reduced_motion_contract():
    css = _read("static/css/config.css")
    for keyframe in (
        "@keyframes rp-view-in",
        "@keyframes rp-ring-draw",
        "@keyframes rp-check-draw",
        "@keyframes rp-scan",
        "@keyframes rp-orb-float",
    ):
        assert keyframe in css, keyframe
    assert ".restore-point-modal" in css
    assert ".rp-dropzone" in css
    assert ".rp-success-ring__check" in css
    reduced_idx = css.rindex("@media (prefers-reduced-motion: reduce)")
    reduced = css[reduced_idx:]
    assert ".restore-point-modal," in reduced
    assert "animation: none !important;" in reduced
    assert ".rp-success-ring__progress" in reduced
