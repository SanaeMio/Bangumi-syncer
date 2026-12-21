"""配置分步保存 E2E 测试：账号成功但配置失败、连点提交锁、账号改动后重存、列表刷新失败。

用 Playwright 路由拦截账号与配置写入，避免污染测试服务端的真实配置/账号数据。
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

_TOKEN = "e2eToken0123456789abcdef"


class ConfigSaveMock:
    """有状态的账号/配置写入模拟：账号存内存列表，配置首次可返回 500。"""

    def __init__(self, *, fail_config_times: int = 1) -> None:
        self.state = {
            "accounts": [],
            "fail_config_times": fail_config_times,
            "fail_account_list_after_bulk": False,
            "bulk_succeeded": False,
        }
        self.bulk_posts: list[dict] = []
        self.config_posts: list[dict] = []
        self.account_gets = 0

    def install(self, page) -> None:
        page.route("**/api/bangumi/accounts/profile**", self._handle_profile)
        page.route("**/api/bangumi/accounts", self._handle_accounts_get)
        page.route("**/api/bangumi/accounts/bulk", self._handle_bulk)
        page.route("**/api/config", self._handle_config)

    @staticmethod
    def _fulfill(route, status: int, payload: dict) -> None:
        route.fulfill(
            status=status,
            content_type="application/json",
            body=json.dumps(payload, ensure_ascii=False),
        )

    def _handle_profile(self, route) -> None:
        """账号资料查询返回空结果，避免 E2E 触碰真实外网。"""
        self._fulfill(
            route,
            200,
            {
                "status": "success",
                "data": {"username": "", "nickname": "", "avatar": ""},
            },
        )

    def _handle_accounts_get(self, route) -> None:
        self.account_gets += 1
        if self.state["fail_account_list_after_bulk"] and self.state["bulk_succeeded"]:
            self._fulfill(route, 500, {"detail": "模拟列表加载失败"})
            return
        accounts = self.state["accounts"]
        self._fulfill(
            route,
            200,
            {
                "status": "success",
                "data": accounts,
                "primary": accounts[0]["section_name"] if accounts else None,
            },
        )

    def _handle_bulk(self, route) -> None:
        payload = route.request.post_data_json or {}
        accounts = payload.get("accounts", [])
        self.bulk_posts.append(payload)
        saved = []
        changed = 0
        for item in accounts:
            section = item.get("section_name") or f"bangumi-{item['username']}"
            existing = next(
                (
                    acc
                    for acc in self.state["accounts"]
                    if acc["section_name"] == section
                ),
                None,
            )
            created = existing is None
            if created:
                existing = {
                    "section_name": section,
                    "username": item.get("username", ""),
                    "media_server_usernames": item.get("media_server_usernames", []),
                    "auth_method": "manual",
                    "nickname": "",
                    "avatar": "",
                    "bangumi_user_id": "",
                    "expires_at": None,
                    "private": bool(item.get("private")),
                    "is_primary": not self.state["accounts"],
                    "enabled": True,
                    "has_token": True,
                }
                self.state["accounts"].append(existing)
                changed += 1
            saved.append(
                {
                    "section_name": section,
                    "username": existing["username"],
                    "created": created,
                    "changed": True,
                }
            )
        self.state["bulk_succeeded"] = True
        self._fulfill(
            route,
            200,
            {
                "status": "success",
                "message": "账号已保存",
                "changed": changed,
                "data": saved,
            },
        )

    def _handle_config(self, route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        payload = route.request.post_data_json or {}
        self.config_posts.append(payload)
        if self.state["fail_config_times"] > 0:
            self.state["fail_config_times"] -= 1
            self._fulfill(route, 500, {"detail": "模拟配置保存失败"})
            return
        self._fulfill(route, 200, {"status": "success", "message": "配置已保存"})


def _open_config_page(page, base_url: str) -> None:
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => { const el = document.querySelector('#match-confidence-threshold');"
        " return !!el && el.value !== '' && !!document.querySelector('#bangumi-accounts-container'); }"
    )
    # 置信度阈值等属于高级项，打开高级设置后可见
    if not page.locator("#config-show-advanced").is_checked():
        page.locator("#config-show-advanced").check()
    page.wait_for_function(
        "() => !document.querySelector('.config-page').classList.contains('config-reveal--animating')",
        timeout=5000,
    )


def _add_account(page, username: str, token: str = _TOKEN) -> None:
    page.get_by_role("button", name="手动添加").click()
    cards = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]')
    card = cards.nth(cards.count() - 1)
    card.locator(".bangumi-account-username").fill(username)
    card.locator(".bangumi-account-token").fill(token)


def _wait_saved_toast(page, text: str = "账号与配置已保存") -> None:
    expect(page.locator("#app-toast-stack")).to_contain_text(text, timeout=10000)


def test_account_saved_config_500_shows_persistent_notice_and_retries_config_only(
    authed_page, base_url: str
):
    """账号成功、配置 500：常驻提示 + 保留输入 + 仅重试配置不重复提交账号。"""
    page = authed_page
    mock = ConfigSaveMock(fail_config_times=1)
    mock.install(page)
    _open_config_page(page, base_url)

    _add_account(page, "e2e_resilient")
    threshold = page.locator("#match-confidence-threshold")
    threshold.fill("0.13")

    status = page.locator("#config-save-status")
    status.wait_for(state="visible", timeout=10000)
    expect(status).to_contain_text("账号已保存，其他配置未保存")
    expect(status.get_by_role("button", name="仅重试配置")).to_be_visible()
    # 用户输入保留
    assert page.locator(".bangumi-account-username").input_value() == "e2e_resilient"
    assert threshold.input_value() == "0.13"
    assert len(mock.bulk_posts) == 1
    assert len(mock.config_posts) == 1

    status.get_by_role("button", name="仅重试配置").click()
    _wait_saved_toast(page)

    # 重试成功后加载账号列表，新卡片拿到服务端 section_name
    page.wait_for_function(
        "() => { const c = document.querySelector('#bangumi-accounts-container > "
        "[id^=\"bangumi-account-\"]'); return c && c.dataset.sectionName === 'bangumi-e2e_resilient' && c.dataset.isNew === '0'; }"
    )
    expect(status).to_have_count(0)

    # 只重试配置：不再发 bulk，配置按最新表单内容提交
    assert len(mock.bulk_posts) == 1
    assert len(mock.config_posts) == 2
    assert float(mock.config_posts[1]["sync"]["match_confidence_threshold"]) == 0.13
    assert len(mock.state["accounts"]) == 1


def test_double_trigger_sends_single_bulk_and_config(authed_page, base_url: str):
    """连点/重复触发共享提交锁：只发一次账号 bulk 与一次配置 POST。"""
    page = authed_page
    mock = ConfigSaveMock(fail_config_times=0)
    mock.install(page)
    _open_config_page(page, base_url)

    _add_account(page, "e2e_double_click")

    page.evaluate(
        """() => {
            window.saveConfig();
            window.saveConfig();
            window.saveConfig();
        }"""
    )

    _wait_saved_toast(page)
    page.wait_for_function(
        "() => { const c = document.querySelector('#bangumi-accounts-container > "
        "[id^=\"bangumi-account-\"]'); return c && c.dataset.sectionName === 'bangumi-e2e_double_click'; }"
    )
    page.wait_for_timeout(900)
    assert len(mock.bulk_posts) == 1
    assert len(mock.config_posts) == 1
    assert mock.state["accounts"] and len(mock.state["accounts"]) == 1


def test_account_changed_after_failure_resaves_new_diff(authed_page, base_url: str):
    """配置失败后又改账号：重试入口重新校验并按新差异提交账号与配置。"""
    page = authed_page
    mock = ConfigSaveMock(fail_config_times=1)
    mock.install(page)
    _open_config_page(page, base_url)

    _add_account(page, "e2e_first")
    status = page.locator("#config-save-status")
    status.wait_for(state="visible", timeout=10000)
    expect(status).to_contain_text("账号已保存，其他配置未保存")

    # 失败后新增第二个账号，再点「仅重试配置」
    _add_account(page, "e2e_second")
    status.get_by_role("button", name="仅重试配置").click()
    _wait_saved_toast(page)

    page.wait_for_function(
        "() => document.querySelectorAll('#bangumi-accounts-container > "
        '[id^="bangumi-account-"]\').length === 2'
    )
    expect(status).to_have_count(0)

    assert len(mock.bulk_posts) == 2
    assert len(mock.config_posts) == 2
    second_bulk_accounts = mock.bulk_posts[1]["accounts"]
    assert [acc["username"] for acc in second_bulk_accounts] == [
        "e2e_first",
        "e2e_second",
    ]
    assert second_bulk_accounts[0]["section_name"] == "bangumi-e2e_first"
    assert second_bulk_accounts[1]["section_name"] is None
    assert {acc["section_name"] for acc in mock.state["accounts"]} == {
        "bangumi-e2e_first",
        "bangumi-e2e_second",
    }


def test_config_saved_but_account_list_refresh_failure_shows_persistent_notice(
    authed_page, base_url: str
):
    """配置成功而账号列表刷新失败：显示「已保存，列表刷新失败」并可重新加载列表。"""
    page = authed_page
    mock = ConfigSaveMock(fail_config_times=0)
    mock.state["fail_account_list_after_bulk"] = True
    mock.install(page)
    _open_config_page(page, base_url)

    _add_account(page, "e2e_refresh_fail")

    status = page.locator("#config-save-status")
    status.wait_for(state="visible", timeout=10000)
    expect(status).to_contain_text("已保存，列表刷新失败")
    expect(status.get_by_role("button", name="重新加载列表")).to_be_visible()
    assert len(mock.config_posts) == 1
    assert len(mock.bulk_posts) == 1
    # 刷新失败时不清空已保存的卡片
    card = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]').first
    assert card.get_attribute("data-section-name") == "bangumi-e2e_refresh_fail"

    mock.state["fail_account_list_after_bulk"] = False
    status.get_by_role("button", name="重新加载列表").click()
    expect(status).to_have_count(0)
    page.wait_for_function(
        "() => { const c = document.querySelector('#bangumi-accounts-container > "
        "[id^=\"bangumi-account-\"]'); return c && c.dataset.sectionName === 'bangumi-e2e_refresh_fail'; }"
    )
    assert len(mock.config_posts) == 1
    assert len(mock.bulk_posts) == 1


def test_account_autosave_success_updates_status_without_duplicate_toast(
    authed_page, base_url: str
):
    """账号卡片修改触发自动保存成功：仅弹一条顶部自动保存 toast，胶囊已移除。"""
    page = authed_page
    mock = ConfigSaveMock(fail_config_times=0)
    mock.install(page)
    _open_config_page(page, base_url)
    assert page.locator("#config-autosave-status").count() == 0

    _add_account(page, "e2e_autosave_silent")
    success_toasts = page.locator(
        "#app-toast-stack .app-toast--success", has_text="配置已自动保存"
    )
    expect(success_toasts).to_contain_text("配置已自动保存", timeout=10000)
    page.wait_for_timeout(200)
    expect(success_toasts).to_have_count(1)
    assert page.locator("#config-autosave-status").count() == 0
    assert len(mock.bulk_posts) == 1
    assert len(mock.config_posts) == 1
