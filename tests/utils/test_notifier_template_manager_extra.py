"""NotificationTemplateManager 补充分支测试（模板目录使用 tmp_path）。"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from app.utils.notifier.template_manager import (
    _TYPE_FIELDS_PLACEHOLDER,
    NotificationTemplateManager,
)


class TestDeriveEpLabel:
    def test_existing_movie_none_and_partial(self):
        assert (
            NotificationTemplateManager.derive_ep_label({"ep_label": "自定义"})
            == "自定义"
        )
        assert (
            NotificationTemplateManager.derive_ep_label({"media_type": "movie"})
            == "剧场版"
        )
        assert NotificationTemplateManager.derive_ep_label({}) == ""
        assert (
            NotificationTemplateManager.derive_ep_label(
                {"season": None, "episode": None}
            )
            == ""
        )
        assert (
            NotificationTemplateManager.derive_ep_label({"season": 2, "episode": None})
            == "S02E00"
        )
        assert (
            NotificationTemplateManager.derive_ep_label({"season": None, "episode": 5})
            == "S00E05"
        )
        assert (
            NotificationTemplateManager.derive_ep_label({"season": 1, "episode": 12})
            == "S01E12"
        )


class TestMergeTypeFields:
    def test_non_dict_returned_unchanged(self):
        mgr = NotificationTemplateManager()
        assert mgr.merge_type_fields([1, 2], {}) == [1, 2]
        assert mgr.merge_type_fields("x", {}) == "x"

    def test_no_sentinel_inject_default_true_adds_fields(self):
        mgr = NotificationTemplateManager()
        with patch.object(
            NotificationTemplateManager, "type_fields", return_value={"summary": "S"}
        ):
            payload = {"a": 1}
            out = mgr.merge_type_fields(payload, {"notification_type": "t"})
        assert out == {"a": 1, "summary": "S"}

    def test_no_sentinel_inject_default_false_keeps_payload(self):
        mgr = NotificationTemplateManager()
        with patch.object(NotificationTemplateManager, "type_fields") as tf:
            payload = {"a": 1}
            out = mgr.merge_type_fields(payload, {}, inject_default=False)
        assert out == {"a": 1}
        tf.assert_not_called()

    def test_sentinel_consumed_recursively_and_injects_fields(self):
        mgr = NotificationTemplateManager()
        payload = {
            "keep": "v",
            "__type_fields__": _TYPE_FIELDS_PLACEHOLDER,
            "nested": {
                "__type_fields__": _TYPE_FIELDS_PLACEHOLDER,
                "inner": 1,
            },
            "items": [{"__type_fields__": _TYPE_FIELDS_PLACEHOLDER}],
        }
        with patch.object(
            NotificationTemplateManager, "type_fields", return_value={"summary": "S"}
        ):
            out = mgr.merge_type_fields(payload, {}, inject_default=False)
        assert out == {
            "keep": "v",
            "nested": {"inner": 1},
            "items": [{}],
            "summary": "S",
        }

    def test_type_fields_missing_meta_and_present(self):
        mgr = NotificationTemplateManager()
        assert mgr.type_fields({"notification_type": "unknown-type-xyz"}) == {}
        meta = MagicMock()
        meta.default_payload_fields.return_value = {
            "summary": "summary_text",
            "blank": "blank",
        }
        with patch("app.core.notification_registry.get_type_meta", return_value=meta):
            out = mgr.type_fields(
                {
                    "notification_type": "x",
                    "summary_text": "内容",
                    "blank": "",
                }
            )
        assert out == {"summary": "内容"}

    def test_consume_sentinel_returns_false_for_scalar(self):
        assert NotificationTemplateManager._consume_sentinel("x") is False
        assert NotificationTemplateManager._consume_sentinel(1) is False


class TestWebhookPayloadRendering:
    def test_no_template_returns_fallback_or_empty(self):
        mgr = NotificationTemplateManager()
        mgr.find_asset = MagicMock(return_value=None)  # type: ignore[method-assign]
        assert mgr.render_webhook_payload({}, fallback={"f": 1}) == {"f": 1}
        assert mgr.render_webhook_payload({}) == {}

    def test_invalid_json_returns_raw_marker(self):
        mgr = NotificationTemplateManager()
        mgr.find_asset = MagicMock(return_value="{bad")  # type: ignore[method-assign]
        assert mgr.render_webhook_payload({"x": 1}) == {"raw": "{bad"}

    def test_non_dict_template_wrapped_in_data(self):
        mgr = NotificationTemplateManager()
        mgr.find_asset = MagicMock(return_value='["{x}"]')  # type: ignore[method-assign]
        with patch.object(mgr, "render_value", return_value=["1"]):
            assert mgr.render_webhook_payload({"x": 1}) == {"data": ["1"]}

    def test_dict_template_merges_type_fields_and_sentinel(self):
        mgr = NotificationTemplateManager()
        tpl = json.dumps(
            {
                "title": "{title}",
                "summary": _TYPE_FIELDS_PLACEHOLDER,
            }
        )
        mgr.find_asset = MagicMock(return_value=tpl)  # type: ignore[method-assign]
        with patch.object(
            NotificationTemplateManager, "type_fields", return_value={"summary": "S"}
        ):
            out = mgr.render_webhook_payload(
                {"title": "标题", "notification_type": "t"}
            )
        assert out == {"title": "标题", "summary": "S"}


class TestRenderEmailVariants:
    def _manager(self, tmp_path, default_files=None, custom_files=None):
        default_dir = tmp_path / "default"
        custom_dir = tmp_path / "custom"
        for base, files in ((default_dir, default_files), (custom_dir, custom_files)):
            if not files:
                continue
            for rel, text in files.items():
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
        return NotificationTemplateManager(
            default_dir=default_dir,
            custom_dir=custom_dir if custom_files else None,
        )

    def test_html_and_txt_subject_unescape_and_ep_label_derived(self, tmp_path):
        mgr = self._manager(
            tmp_path,
            {
                "email/default.html": (
                    "<html><head><title>{title} {ep_label}</title>"
                    "<style>.x{color:red}</style></head>"
                    "<body><p>{body}</p><script>bad()</script></body></html>"
                ),
                "email/default.txt": "标题: {title}\n\n\n{body}\n",
            },
        )
        data = {
            "title": "<A&B>",
            "body": "正文",
            "season": 1,
            "episode": 2,
        }
        rendered = mgr.render_email(data)
        assert rendered["subject"] == "<A&B> S01E02"
        assert "<A&B>" not in rendered["html"]
        assert "&lt;A&amp;B&gt;" in rendered["html"]
        assert rendered["body"] == "标题: <A&B>\n\n正文"
        assert data.get("ep_label") is None  # 不修改调用方字典

    def test_html_without_txt_uses_html_to_text(self, tmp_path):
        mgr = self._manager(
            tmp_path,
            {
                "email/default.html": (
                    "<html><body><style>.x{}</style><script>s()</script>"
                    "<h1>标题</h1><p>段落</p><div>第二段</div></body></html>"
                )
            },
        )
        rendered = mgr.render_email({"payload_title": "邮件主题", "title": "标题"})
        assert rendered["subject"] == "[Bangumi-Syncer] 邮件主题"
        assert rendered["html"] is not None
        body = rendered["body"]
        assert "标题" in body and "段落" in body
        assert "color" not in body and "s()" not in body

    def test_html_without_title_tag_uses_type_display_name_fallback(self, tmp_path):
        mgr = self._manager(
            tmp_path, {"email/default.html": "<html><body>{title}</body></html>"}
        )
        rendered = mgr.render_email({"type_display_name": "同步失败", "title": "x"})
        assert rendered["subject"] == "[Bangumi-Syncer] 同步失败"

    def test_only_txt_template(self, tmp_path):
        mgr = self._manager(tmp_path, {"email/default.txt": "行1\n\n\n行2\n\n"})
        rendered = mgr.render_email(
            {"payload_title": "", "type_display_name": "", "title": "x"}
        )
        assert rendered["subject"] == "[Bangumi-Syncer]"
        assert rendered["html"] is None
        assert rendered["body"] == "行1\n\n行2"

    def test_no_templates(self, tmp_path):
        mgr = self._manager(tmp_path)
        rendered = mgr.render_email({"type_display_name": "T"})
        assert rendered == {
            "subject": "[Bangumi-Syncer] T",
            "body": None,
            "html": None,
        }

    def test_collapse_blank_lines_and_html_to_text_helpers(self):
        assert (
            NotificationTemplateManager._collapse_blank_lines("\n a \n\n\n b \n\n")
            == "a\n\nb"
        )
        assert (
            NotificationTemplateManager._html_to_text(
                "<style>.x{}</style><p>A</p><p></p><div>B</div>"
            )
            == "A\n\nB"
        )


class TestTemplateListingAndInApp:
    def test_list_templates_merges_custom_override(self, tmp_path):
        default = tmp_path / "default"
        custom = tmp_path / "custom"
        (default / "email").mkdir(parents=True)
        (custom / "email").mkdir(parents=True)
        (default / "email" / "default.html").write_text("d", encoding="utf-8")
        (default / "email" / "other.html").write_text("o", encoding="utf-8")
        (custom / "email" / "default.html").write_text("c", encoding="utf-8")
        (custom / "email" / "new.html").write_text("n", encoding="utf-8")
        mgr = NotificationTemplateManager(default_dir=default, custom_dir=custom)
        out = mgr.list_templates("email")
        assert {"name": "default", "source": "custom"} in out
        assert {"name": "other", "source": "default"} in out
        assert {"name": "new", "source": "custom"} in out
        assert len(out) == 3
        assert mgr.get_template_content("email", "other", "html") == "o"

    def test_list_templates_empty_when_dirs_missing(self, tmp_path):
        mgr = NotificationTemplateManager(
            default_dir=tmp_path / "nope", custom_dir=tmp_path / "nope2"
        )
        assert mgr.list_templates("webhook", "json") == []

    def test_render_in_app_with_and_without_templates(self, tmp_path):
        default = tmp_path / "default"
        default.mkdir()
        mgr = NotificationTemplateManager(default_dir=default)
        assert mgr.render_in_app("missing", {"x": 1}) == {
            "title": None,
            "body": None,
        }
        (default / "in_app").mkdir()
        (default / "in_app" / "x.title.txt").write_text("标题 {x}", encoding="utf-8")
        (default / "in_app" / "x.body.txt").write_text("正文 {x}", encoding="utf-8")
        assert mgr.render_in_app("x", {"x": "值"}) == {
            "title": "标题 值",
            "body": "正文 值",
        }
