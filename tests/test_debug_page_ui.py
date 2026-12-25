"""调试工具页纵向步骤条（连接线）样式回归。"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_TEMPLATE = _REPO / "templates" / "debug.html"
_CSS = _REPO / "static" / "css" / "debug.css"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _css() -> str:
    return re.sub(r"/\*.*?\*/", "", _read(_CSS), flags=re.S)


def _rule(css: str, selector: str) -> str:
    match = re.search(
        r"(?:^|\})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", css, re.S
    )
    assert match, f"missing CSS rule for {selector}"
    return match.group(1)


class TestDebugStepper:
    def test_all_tool_cards_use_stepper_items(self):
        html = _read(_TEMPLATE)
        assert html.count('class="card-body debug-stepper"') == 3
        assert html.count("debug-tool debug-stepper") == 1
        assert html.count("debug-tool--divided debug-stepper") == 1
        assert html.count('class="debug-stepper__item"') == 14
        assert (
            html.count('class="debug-step"') + html.count('class="debug-step mt-3"')
            == 14
        )

    def test_connector_line_uses_theme_tokens_and_skips_last_item(self):
        css = _css()
        item = _rule(css, ".debug-page .debug-stepper__item")
        assert "position: relative;" in item
        assert "isolation: isolate;" in item

        connector = _rule(
            css, ".debug-page .debug-stepper__item:not(:last-child)::before"
        )
        assert 'content: "";' in connector
        assert "position: absolute;" in connector
        assert "top: 1.25rem;" in connector
        assert "bottom: calc(-1 * var(--app-space-4));" in connector
        assert "width: 2px;" in connector
        assert "var(--app-primary)" in connector
        assert "var(--app-divider)" in connector
        assert "z-index: -1;" in connector
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", connector)

    def test_open_select_lifts_step_above_following_steps(self):
        css = _css()
        rule = _rule(css, ".debug-page .debug-stepper__item:has(.dropdown-menu.show)")
        assert "z-index: 50;" in rule
