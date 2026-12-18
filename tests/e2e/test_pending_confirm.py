"""候选确认页统一确认框 E2E：危险操作语义、初始焦点与取消不发请求。"""

from __future__ import annotations

import json
import re

import pytest

pytestmark = pytest.mark.e2e


def _record(status: str = "rejected") -> dict:
    return {
        "id": 1,
        "status": status,
        "request_title": "测试番剧",
        "request_season": 1,
        "request_episode": 1,
        "source": "plex",
        "candidates_json": "[]",
        "created_at": "2026-01-01T00:00:00",
        "agent_run_status": None,
        "llm_subject_id": None,
    }


def test_delete_candidate_uses_confirm_dialog_danger_and_escape_cancels(
    authed_page, base_url: str
):
    page = authed_page
    delete_requests = []

    def _list_route(route):
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {"status": "success", "data": {"records": [_record()], "total": 1}}
            ),
        )

    def _delete_route(route):
        delete_requests.append(route.request)
        route.fulfill(
            status=200,
            content_type="application/json",
            body='{"status": "success", "message": "已删除"}',
        )

    page.route(re.compile(r"/api/pending-candidates\?"), _list_route)
    page.route("**/api/pending-candidates/1", _delete_route)

    page.goto(f"{base_url}/pending-candidates")
    page.wait_for_selector('#pending-candidates-table button[title="删除"]')

    delete_button = page.locator('#pending-candidates-table button[title="删除"]')
    delete_button.click()

    modal = page.locator("#appConfirmModal")
    modal.wait_for(state="visible")
    page.wait_for_function(
        "() => document.activeElement && document.activeElement.id === 'appConfirmCancel'"
    )
    assert modal.locator("#appConfirmTitle").inner_text() == "删除候选记录"
    assert "永久删除" in modal.locator("#appConfirmMessage").inner_text()
    assert "btn-danger" in (modal.locator("#appConfirmOk").get_attribute("class") or "")

    # Esc 视为取消：关闭确认框且不发送 DELETE
    page.keyboard.press("Escape")
    modal.wait_for(state="hidden")
    page.wait_for_timeout(200)
    assert delete_requests == []
    assert page.locator('#pending-candidates-table button[title="删除"]').count() == 1

    # 再次打开并确认：只发一次 DELETE
    delete_button.click()
    modal.wait_for(state="visible")
    modal.locator("#appConfirmOk").click()
    page.wait_for_timeout(300)
    assert len(delete_requests) == 1
    assert delete_requests[0].method == "DELETE"
