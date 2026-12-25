"""通知规则弹窗（新建 / 编辑）前端契约测试。

锁定本次打磨的关键点：
- 启用开关标签为干净的「启用」，旧文案与杂乱图标消失；
- 标签 / 必填星号 / 事件与渠道容器统一走弹窗专属样式类，不再依赖内联高度；
- 事件与渠道选项按主题 token 渲染，保留原 id / class 钩子与提交逻辑；
- 暗色与主题切换依赖 token，弹窗样式段不出现硬编码颜色。
"""

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _REPO_ROOT / "templates" / "config.html"
_JS = _REPO_ROOT / "static" / "js" / "config" / "notification.js"
_CSS = _REPO_ROOT / "static" / "css" / "config.css"


def _modal() -> str:
    html = _TEMPLATE.read_text(encoding="utf-8")
    start = html.index("<!-- 通知规则模态框 -->")
    end = html.index("<!-- 删除通知规则确认模态框 -->")
    return html[start:end]


def _modal_css_section() -> str:
    css = _CSS.read_text(encoding="utf-8")
    start = css.index("/* ---------- 通知规则模态框")
    end = css.index("/* ---------- 动效 ---------- */")
    return css[start:end]


def _block(css: str, selector: str) -> str:
    return css.split(f"{selector} {{", 1)[1].split("}", 1)[0]


class TestNotificationRuleModalTemplate:
    def test_modal_root_and_dialog_contract(self):
        modal = _modal()
        assert 'class="modal fade notification-rule-modal"' in modal
        assert 'id="notificationRuleModal"' in modal
        assert 'aria-labelledby="notification-rule-modal-title"' in modal
        assert 'aria-modal="true"' in modal
        assert (
            'class="modal-dialog modal-lg modal-dialog-centered '
            'modal-dialog-scrollable"' in modal
        )
        assert 'id="notification-rule-modal-title"' in modal

    def test_enabled_switch_label_is_clean(self):
        modal = _modal()
        match = re.search(
            r'<label[^>]*for="notification-rule-enabled"[^>]*>(.*?)</label>',
            modal,
            re.S,
        )
        assert match, "缺少 for=notification-rule-enabled 的标签"
        label_html = match.group(1)
        assert label_html.strip() == "启用"
        assert "<i" not in label_html
        assert "启用此规则" not in modal
        assert "启用此规则" not in _TEMPLATE.read_text(encoding="utf-8")
        # 开关可点击标签切换，且沿用现有 form-switch 样式
        assert 'id="notification-rule-enabled"' in modal
        assert 'role="switch"' in modal
        assert "form-check form-switch" in modal

    def test_field_labels_are_unified_without_icons(self):
        modal = _modal()
        for name in ("规则名称", "触发事件", "通知渠道"):
            assert name in modal
        for icon_cls in (
            "bi-toggle-on",
            "bi-tag",
            "bi-lightning",
            "bi-sliders",
            "bi-exclamation-circle",
        ):
            assert icon_cls not in modal, icon_cls
        assert 'class="form-label notification-rule-modal__label"' in modal
        # 两处必填星号统一样式且对读屏隐藏（输入本身已有 required）
        assert modal.count('class="notification-rule-modal__required"') == 2
        assert modal.count('aria-hidden="true">*</span>') == 2

    def test_options_containers_use_scoped_class_not_inline_height(self):
        modal = _modal()
        for container_id in (
            "notification-rule-types-container",
            "notification-rule-channels-container",
        ):
            tag = re.search(rf'<div[^>]*id="{container_id}"[^>]*>', modal, re.S).group(
                0
            )
            assert "notification-rule-options" in tag
            assert "border rounded" not in tag
            assert "max-height" not in tag
            assert "overflow-y" not in tag
        # 原有表单钩子、分组语义与说明文案保留
        for token in (
            'id="notification-rule-form"',
            'id="notification-rule-id"',
            'id="notification-rule-name"',
            'id="notification-rule-types-container"',
            'data-types-prefix="rule-type-"',
            'id="notification-rule-channels-container"',
            'aria-labelledby="notification-rule-types-label"',
            'aria-labelledby="notification-rule-channels-label"',
            'aria-describedby="notification-rule-channels-error"',
            "勾选需要触发的事件，不勾选则匹配所有事件",
            "请至少选择一个通知渠道",
            'onclick="saveNotificationRule()"',
        ):
            assert token in modal, token
        assert modal.count('role="group"') == 2

    def test_footer_actions_preserve_dismiss_and_save(self):
        modal = _modal()
        assert 'class="btn btn-secondary" data-bs-dismiss="modal"' in modal
        assert 'class="btn btn-primary"' in modal
        assert 'onclick="saveNotificationRule()"' in modal
        assert "取消" in modal
        assert "保存" in modal


class TestNotificationRuleModalScript:
    def test_modal_title_updates_use_plain_text(self):
        js = _JS.read_text(encoding="utf-8")
        assert (
            "document.getElementById('notification-rule-modal-title').textContent" in js
        )
        assert "'编辑通知规则'" in js
        assert "'新建通知规则'" in js
        assert '<i class="bi bi-pencil me-2"></i>编辑通知规则' not in js
        assert '<i class="bi bi-bell me-2"></i>新建通知规则' not in js

    def test_type_options_render_clean_grouped_items(self):
        js = _JS.read_text(encoding="utf-8")
        section = js.split("async function loadNotificationTypes(", 1)[1].split(
            "function renderWebhookListInChannelModal", 1
        )[0]
        assert "notification-rule-group-title" in section
        assert "notification-rule-option rule-channel-item" in section
        assert "notification-rule-option__name" in section
        assert "notification-rule-option__desc" in section
        assert "escapeHtml(t.display_name)" in section
        assert "escapeHtml(t.description)" in section
        # 不再把彩色 emoji 图标拼进选项文本
        assert "t.icon" not in section

    def test_channel_options_keep_checkbox_hook_and_flat_group_titles(self):
        js = _JS.read_text(encoding="utf-8")
        section = js.split("async function loadNotificationChannelsForRule(", 1)[
            1
        ].split("function setRuleChannelsCheckboxes", 1)[0]
        assert "rule-channel-checkbox" in section
        assert "notification-rule-option rule-channel-item" in section
        assert "notification-rule-group-title" in section
        assert "notification-rule-group-title__count" in section
        assert "notification-rule-empty" in section
        assert "typeIconMap" not in section

    def test_existing_submit_and_edit_logic_is_preserved(self):
        js = _JS.read_text(encoding="utf-8")
        for name in (
            "showNotificationRuleModal",
            "loadNotificationChannelsForRule",
            "setRuleChannelsCheckboxes",
            "clearRuleChannelsCheckboxes",
            "getRuleChannelsCheckboxes",
            "saveNotificationRule",
            "clearNotificationTypeCheckboxes",
            "setNotificationTypeCheckboxes",
            "getNotificationTypeCheckboxes",
            "loadNotificationTypes",
        ):
            assert f"function {name}" in js, name
        assert "getElementById('notification-rule-enabled').checked" in js
        assert "rule-channel-checkbox:checked" in js


class TestNotificationRuleModalStyles:
    def test_modal_shell_layout_uses_design_tokens(self):
        css = _modal_css_section()
        dialog = _block(css, ".notification-rule-modal .modal-dialog")
        assert "width: calc(100% - 2rem);" in dialog
        assert "max-width: 680px;" in dialog
        content = _block(css, ".notification-rule-modal .modal-content")
        assert "border: 1px solid var(--app-border);" in content
        assert "border-radius: var(--app-radius-card-sm);" in content
        assert "background: var(--app-bg-card);" in content
        header = _block(css, ".notification-rule-modal .modal-header")
        assert "border-bottom: 1px solid var(--app-divider);" in header
        form = _block(css, ".notification-rule-form")
        assert "display: flex;" in form
        assert "flex-direction: column;" in form
        assert "gap: 1rem;" in form

    def test_labels_inputs_and_switch_row_are_aligned(self):
        css = _modal_css_section()
        label = _block(css, ".notification-rule-modal__label")
        assert "font-size: var(--app-fs-sm);" in label
        assert "font-weight: 600;" in label
        assert "color: var(--app-text-dim);" in label
        required = _block(css, ".notification-rule-modal__required")
        assert "color: var(--app-red);" in required
        switch_row = _block(css, ".notification-rule-modal__switch-row")
        assert "display: flex;" in switch_row
        assert "align-items: center;" in switch_row
        assert "background: color-mix(" in switch_row
        sw = _block(css, ".notification-rule-modal__switch-row .form-check.form-switch")
        assert "gap: 0.6rem;" in sw
        assert "min-height: 1.75rem;" in sw
        control = _block(css, ".notification-rule-modal .form-control")
        assert "min-height: var(--app-field-h);" in control
        assert "border: 1px solid var(--app-border);" in control
        assert "border-radius: var(--app-radius-input);" in control
        assert "background-color: var(--app-bg-input);" in control

    def test_option_lists_reduce_nesting_and_native_scrollbar(self):
        css = _modal_css_section()
        options = _block(css, ".notification-rule-modal .notification-rule-options")
        assert "max-height: 13.5rem;" in options
        assert "overflow-y: auto;" in options
        assert "overscroll-behavior: contain;" in options
        assert "border: 1px solid var(--app-border);" in options
        assert "border-radius: var(--app-radius-sm);" in options
        assert "background: color-mix(" in options
        assert "scrollbar-width: thin;" in options
        assert "scrollbar-color:" in options
        assert (
            ".notification-rule-modal .notification-rule-options::-webkit-scrollbar"
            in css
        )
        item = _block(css, ".notification-rule-modal .rule-channel-item")
        assert "display: flex;" in item
        assert "align-items: flex-start;" in item
        assert "padding: 0.4rem 0.5rem;" in item
        assert "border-radius: var(--app-radius-xs);" in item
        label = _block(
            css, ".notification-rule-modal .rule-channel-item .form-check-label"
        )
        assert "font-size: var(--app-fs-sm);" in label
        assert "line-height: 1.45;" in label
        group = _block(css, ".notification-rule-modal .notification-rule-group-title")
        assert "font-size: var(--app-fs-xs);" in group
        assert "color: var(--app-text-muted);" in group

    def test_error_hint_and_footer_are_refined(self):
        css = _modal_css_section()
        hint = _block(css, ".notification-rule-modal__hint")
        assert "font-size: var(--app-fs-xs);" in hint
        assert "color: var(--app-text-muted);" in hint
        error = _block(css, ".notification-rule-modal__error")
        assert "display: inline-flex;" in error
        assert "align-self: flex-start;" in error
        assert "background: var(--app-red-soft);" in error
        assert "color: color-mix(" in error
        assert "border-radius: var(--app-radius-pill);" in error
        footer = _block(css, ".notification-rule-modal .modal-footer")
        assert "display: flex;" in footer
        assert "justify-content: flex-end;" in footer
        assert "gap: 0.5rem;" in footer
        assert "border-top: 1px solid var(--app-divider);" in footer
        btn = _block(css, ".notification-rule-modal .modal-footer .btn")
        assert "min-height: 2.375rem;" in btn
        assert "font-size: var(--app-fs-sm);" in btn
        assert "border-radius: var(--app-radius-btn);" in btn

    def test_mobile_adjustments_and_token_only_colors(self):
        css = _modal_css_section()
        assert "@media (max-width: 575.98px) {" in css
        mobile = css.split("@media (max-width: 575.98px) {", 1)[1]
        assert "width: calc(100% - 0.75rem);" in mobile
        assert "max-height: 11rem;" in mobile
        assert "min-height: 44px;" in mobile
        assert (
            ".notification-rule-modal .modal-footer .btn {\n    flex: 1 1 0;" in mobile
        )
        # 弹窗样式段不写死亮色/暗色值，全部走主题 token（暗色自动跟随）
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
        assert "rgba(255" not in css
