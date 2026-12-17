"""
页面路由模块
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..core.app_version import get_display_version
from ..core.config import config_manager
from ..core.dashboard_registry import (
    dashboard_layout,
    layout_height,
)
from ..core.public_url import get_public_base_path, redirect_public
from ..core.web_templates import get_templates
from ..utils.bgm_image_url import build_poster_cache_namespace
from .deps import get_current_user_from_cookie


def _login_redirect(request: Request):
    """重定向到登录页，携带当前站内路径作为 next 参数"""
    path = request.url.path
    base = get_public_base_path()
    if base and path.startswith(base):
        path = path[len(base) :]
    if not path or path == "/login":
        path = "/dashboard"
    return redirect_public(f"/login?next={path}")


def _llm_cards_enabled() -> bool:
    """LLM 相关卡片是否已有调用数据可展示

    口径与 llm_match_scheduler 一致：未配置 LLM api_key 时不会有任何调用记录，
    首页的 LLM 卡片默认保持隐藏（用户仍可在「自定义」里打开）。
    """
    return bool(config_manager.get_llm_config().get("api_key"))


templates = get_templates()

# 创建页面路由
router = APIRouter(tags=["pages"])


@router.get("/", response_class=HTMLResponse)
async def root(request: Request) -> HTMLResponse:
    """根路径重定向到仪表板"""
    return redirect_public("/dashboard")


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    """仪表板页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    cards_layout = dashboard_layout()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "app_display_version": get_display_version(),
            "dashboard_layout": cards_layout,
            "dashboard_grid_height": layout_height(cards_layout),
            "dashboard_llm_available": _llm_cards_enabled(),
            "poster_cache_ns": build_poster_cache_namespace(
                config_manager.get("dev", "bgm_api_proxy", fallback=""),
                config_manager.get("dev", "bgm_image_proxy", fallback=""),
            ),
        },
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    """登录页面"""
    # 只有真实登录用户才回仪表板：认证关闭时 get_current_user_from_cookie 恒返回
    # auth_disabled 的伪用户，若也重定向会让 /login 永远看不到、登出后立即闪回
    user = get_current_user_from_cookie(request)
    if user and not user.get("auth_disabled"):
        return redirect_public("/dashboard")

    return templates.TemplateResponse(request, "login.html")


@router.get("/config", response_class=HTMLResponse)
async def config_page(request: Request) -> HTMLResponse:
    """配置管理页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "config.html", {"user": user})


@router.get("/records", response_class=HTMLResponse)
async def records_page(request: Request):
    """同步记录页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "records.html", {"user": user})


@router.get("/mappings", response_class=HTMLResponse)
async def mappings_page(request: Request):
    """映射管理页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "mappings.html", {"user": user})


@router.get("/match-records")
async def match_records_page(request: Request):
    """匹配记录页面（已合并至同步记录，保留重定向兼容旧链接）"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    record_id = request.query_params.get("id")
    if record_id:
        return redirect_public(f"/records?open={record_id}&tab=match")
    return redirect_public("/records")


@router.get("/pending-candidates", response_class=HTMLResponse)
async def pending_candidates_page(request: Request):
    """待确认候选页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(
        request, "pending_candidates.html", {"user": user}
    )


@router.get("/agent-runs", response_class=HTMLResponse)
async def agent_runs_page(request: Request):
    """运行观测页面（Agent 会话列表 + 执行过程详情）"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "agent_runs.html", {"user": user})


@router.get("/bangumi-replay", response_class=HTMLResponse)
async def bangumi_replay_page(request: Request):
    """待同步队列（Replay 补发）页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "bangumi_replay.html", {"user": user})


@router.get("/debug", response_class=HTMLResponse)
async def debug_page(request: Request):
    """调试工具页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "debug.html", {"user": user})


@router.get("/logs", response_class=HTMLResponse)
async def logs_page(request: Request):
    """日志页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "logs.html", {"user": user})


@router.get("/bangumi-archive", response_class=HTMLResponse)
async def bangumi_archive_page(request: Request):
    """Bangumi Archive 离线查询层管理页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "bangumi_archive.html", {"user": user})


@router.get("/trakt/config", response_class=HTMLResponse)
async def trakt_config_page(request: Request) -> HTMLResponse:
    """Trakt 配置页面"""
    user = get_current_user_from_cookie(request)
    if not user:
        return _login_redirect(request)

    return templates.TemplateResponse(request, "trakt/config.html", {"user": user})


@router.get("/trakt/auth/success", response_class=HTMLResponse)
async def trakt_auth_success_page(request: Request) -> HTMLResponse:
    """Trakt 授权成功页面（不需要认证）"""
    auto_added = request.query_params.get("auto_added", "")
    account = request.query_params.get("account", "")
    return templates.TemplateResponse(
        request,
        "trakt/auth_success.html",
        {"auto_added": auto_added, "account": account},
    )


@router.get("/trakt/auth", response_class=HTMLResponse)
async def trakt_auth_error_page(request: Request) -> HTMLResponse:
    """Trakt 授权错误页面（不需要认证）"""
    status = request.query_params.get("status", "")
    message = request.query_params.get("message", "")

    return templates.TemplateResponse(
        request,
        "trakt/auth_error.html",
        {"status": status, "message": message},
    )
