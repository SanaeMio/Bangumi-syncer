"""
主应用文件
"""

import asyncio
import os
import re
import urllib.parse
from contextlib import asynccontextmanager
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request
from fastmcp.utilities.lifespan import combine_lifespans
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import JSONResponse

from app.plugins.builtin.bangumi_archive.airing_calendar_api import (
    router as airing_calendar_router,
)
from app.plugins.builtin.bangumi_archive.api import router as bangumi_archive_router
from app.plugins.builtin.bangumi_replay.api import router as bangumi_replay_router
from app.plugins.builtin.feiniu.api import router as feiniu_router
from app.plugins.builtin.feiniu.sync_service import ensure_feiniu_startup_watermark
from app.plugins.builtin.fongmi.api import router as fongmi_router
from app.plugins.builtin.summary.api import router as summary_jobs_router
from app.plugins.builtin.trakt.api import router as trakt_router

from .api.agent_runs import router as agent_runs_router
from .api.app_release import router as app_release_router
from .api.auth import router as auth_router
from .api.bangumi_accounts import router as bangumi_accounts_router
from .api.bangumi_oauth import router as bangumi_oauth_router
from .api.bgm_poster import router as bgm_poster_router
from .api.config import router as config_router
from .api.health import router as health_router
from .api.inbox import router as inbox_router
from .api.llm import router as llm_router
from .api.logs import router as logs_router
from .api.mappings import router as mappings_router
from .api.notification import router as notification_router
from .api.pages import router as pages_router
from .api.plugins import router as plugins_router
from .api.proxy import router as proxy_router
from .api.region_overrides import router as region_overrides_router
from .api.restore_point import router as restore_point_router
from .api.sync import root_router, router as sync_router
from .api.upgrade import router as upgrade_router
from .core.app_version import get_version, get_version_info, get_version_name
from .core.background_tasks import (
    cancel_all as cancel_background_tasks,
    register_background_task,
    wait_all as wait_background_tasks,
)
from .core.cached_static import CachedStaticFiles
from .core.config import config_manager
from .core.database import database_manager
from .core.logging import install_stdlib_logging_bridge, log_request_id, logger
from .core.public_url import get_public_base_path
from .core.scheduler_registry import scheduler_registry
from .core.startup_info import startup_info
from .mcp.server import mcp_app
from .services.mapping_service import mapping_service
from .services.scheduler_bootstrap import register_all as register_schedulers
from .services.sync_service import sync_service
from .utils.release_markdown import content_img_sources

# 创建FastAPI应用（root_path 便于反代子路径下 OpenAPI 等）
_app_kw: dict = {
    "title": get_version_name(),
    "description": get_version_info()["description"],
    "version": get_version(),
}
_rp = get_public_base_path()
if _rp:
    _app_kw["root_path"] = _rp


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动与关闭"""
    # 先接管标准库 logging / Uvicorn 日志，保证后续所有日志走统一管线
    install_stdlib_logging_bridge()

    # ===== 启动 =====
    startup_info.print_info("🚀 应用启动中...")
    startup_info.print_separator()

    # 启动期校验：未配置 [auth] secret_key 时告警（敏感值与 replay_delta 将明文存储）
    try:
        from app.core.config_secret_crypto import warn_if_master_missing

        warn_if_master_missing()
    except Exception as e:
        logger.warning(f"启动期 secret_key 校验失败: {e}")

    # 将旧 INI 账号段一次性迁移到数据库（幂等），账号以 DB 为唯一真相源
    try:
        from app.core.accounts import migrate_ini_accounts_to_db

        migrated = migrate_ini_accounts_to_db()
        if migrated:
            startup_info.print_success(f"迁移了 {migrated} 个 bangumi 账号到数据库")
    except Exception as e:
        startup_info.print_error(f"迁移 bangumi 账号到数据库失败: {e}")

    try:
        from app.plugins.manager import plugin_manager
        from app.plugins.router import plugin_router

        plugin_router.attach(app)
        await plugin_manager.bootstrap()
        startup_info.print_success(
            f"已加载 {len(plugin_manager.list_manifests())} 个插件"
        )
    except Exception as e:
        startup_info.print_error(f"加载插件失败: {e}")

    # 把历史 [sync] blocked_keywords 导入屏蔽关键词表（幂等：表非空则跳过）。
    # 黑名单已统一到 DB（WebUI 管理），此迁移保证老用户配置不丢失。
    try:
        from app.core.database import database_manager as _db

        raw_keywords = config_manager.get("sync", "blocked_keywords", fallback="")
        imported = _db.migrate_blocked_keywords_from_config(raw_keywords or "")
        if imported:
            startup_info.print_success(f"迁移了 {imported} 条屏蔽关键词到数据库")
    except Exception as e:
        startup_info.print_error(f"迁移屏蔽关键词失败: {e}")

    try:
        from app.core.accounts import list_bangumi_accounts

        accounts = list_bangumi_accounts()
        mappings = mapping_service.get_all_mappings()
        startup_info.print_success(f"加载了 {len(accounts)} 个 bangumi 账号（数据库）")
        startup_info.print_success(f"加载了 {len(mappings)} 个自定义映射")
    except Exception as e:
        startup_info.print_error(f"启动时加载配置信息失败: {e}")

    startup_info.print_separator()

    try:
        ensure_feiniu_startup_watermark()
    except Exception as e:
        logger.debug(f"飞牛启动水位检查: {e}")

    # 清理超过保留天数的同步记录，控制数据库体积
    try:
        retention_days = int(
            config_manager.get_config("dev", "sync_records_retention_days", 0)
        )
        database_manager.cleanup_old_records(retention_days)
        # 复用同一保留期清理待同步队列的 synced/abandoned 历史记录
        # （pending 是待处理任务，永不清理）
        database_manager.cleanup_pending_sync_queue(retention_days)
    except Exception as e:
        logger.warning(f"启动时清理旧同步记录失败（不影响主流程）: {e}")

    # 标记残留的未闭合 span（上次进程中断遗留的 running → error），best-effort
    try:
        marked = database_manager.agent_runs.mark_residual_running_spans()
        if marked:
            logger.info(
                f"启动清理：{marked} 条未闭合 span 已标记为 error（进程中断遗留）"
            )
    except Exception as e:
        logger.warning(f"启动清理未闭合 span 失败（不影响主流程）: {e}")

    try:
        register_schedulers()
        # 绑定配置热重载运行时：之后的外部配置修改自动调度到主事件循环
        try:
            from .services.config_runtime import config_runtime

            config_runtime.bind_event_loop(asyncio.get_running_loop())
        except Exception as e:
            logger.warning(f"配置热重载运行时初始化失败: {e}")
        scheduler_config = config_manager.get_scheduler_config()
        startup_delay = scheduler_config.get("startup_delay", 30)
        logger.info(f"调度器将在 {startup_delay} 秒后启动...")

        async def delayed_scheduler_start() -> None:
            await asyncio.sleep(startup_delay)
            await scheduler_registry.start_all()

        register_background_task(delayed_scheduler_start())
    except Exception as e:
        logger.error(f"启动调度器失败: {e}")

    startup_info.print_startup_complete()

    yield

    # ===== 关闭 =====
    logger.info("Bangumi-Syncer 正在关闭...")

    # 取消所有后台 fire-and-forget 任务，并等待最多 5 秒让它们清理资源
    cancel_background_tasks()
    await wait_background_tasks(timeout=5.0)

    try:
        await scheduler_registry.stop_all()
    except Exception as e:
        logger.error(f"停止调度器失败: {e}")

    sync_pool_closed = False
    try:
        sync_pool_closed = await asyncio.to_thread(sync_service.shutdown, 10.0)
        if sync_pool_closed:
            logger.info("同步服务线程池已关闭")
        else:
            logger.warning(
                "同步服务线程池关闭超时，仍有任务未结束；跳过关闭数据库以避免并发写"
            )
    except Exception as e:
        logger.error(f"关闭同步服务线程池失败: {e}")

    if sync_pool_closed:
        try:
            database_manager.close()
            logger.info("数据库连接已关闭")
        except Exception as e:
            logger.error(f"关闭数据库连接失败: {e}")
    else:
        logger.warning("同步线程仍可能访问数据库，本次关闭不主动断开数据库连接")


# 合并 MCP lifespan（FastMCP 内部资源启停）到主应用 lifespan
_app_kw["lifespan"] = combine_lifespans(lifespan, mcp_app.lifespan)
app = FastAPI(**_app_kw)


# X-Request-ID 透传/生成规则：仅接受可见 ASCII 标点类安全字符，
# 拒绝 ]/[ 等会破坏日志行头结构的字符；缺失或不合法时自动生成。
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._~:+-]{1,64}$")


async def request_context_middleware(request: Request, call_next):
    """为请求注入 request_id（X-Request-ID 头或生成的短 ID），日志行关联 [req:...]。

    注册顺序说明：本中间件先于 csp_middleware 注册，但 Starlette 的
    add_middleware 用 insert(0, ...) 将后注册者置于更外层，故实际执行
    顺序（外→内）为 csp_middleware → request_context_middleware → 路由。
    request_id 在 call_next 之前经 contextvar 设置，请求期间（含线程池
    任务，经 copy_context 传播）内所有日志行都携带同一个 request_id；
    csp_middleware 仅在响应阶段追加安全头、不记日志，故最外层位置无影响。
    """
    raw = request.headers.get("X-Request-ID", "").strip()
    if _REQUEST_ID_RE.fullmatch(raw):
        rid = raw
    else:
        rid = uuid4().hex[:12]
    token = log_request_id.set(rid)
    try:
        response = await call_next(request)
    finally:
        log_request_id.reset(token)
    response.headers["X-Request-ID"] = rid
    return response


app.middleware("http")(request_context_middleware)


# 创建静态文件和模板目录
os.makedirs("static", exist_ok=True)
os.makedirs("templates", exist_ok=True)

# 挂载静态文件：带 ?v= 的请求长缓存 + immutable，裸地址 1 小时（见 CachedStaticFiles）
app.mount("/static", CachedStaticFiles(directory="static"), name="static")

# 压缩响应体（CSS / JS / HTML 均受益）；阈值 1000 字节，小文件（favicon 等）不压缩
app.add_middleware(GZipMiddleware, minimum_size=1000)

# 注册路由
app.include_router(sync_router)
app.include_router(root_router)  # 无前缀的同步接口（包含媒体服务器接口）
app.include_router(auth_router)
app.include_router(config_router)
app.include_router(bgm_poster_router)
app.include_router(mappings_router)
app.include_router(logs_router)
app.include_router(pages_router)
app.include_router(plugins_router)
app.include_router(health_router)
app.include_router(app_release_router)
app.include_router(proxy_router)
app.include_router(notification_router)
app.include_router(restore_point_router)
app.include_router(llm_router)
app.include_router(summary_jobs_router)
app.include_router(inbox_router)
app.include_router(trakt_router)
app.include_router(feiniu_router)
app.include_router(fongmi_router)
app.include_router(upgrade_router)
app.include_router(bangumi_accounts_router)
app.include_router(bangumi_archive_router)
app.include_router(bangumi_oauth_router)
app.include_router(bangumi_replay_router)
app.include_router(agent_runs_router)
app.include_router(airing_calendar_router)
app.include_router(region_overrides_router)


# ─────────────────────────────────────────────────────────────────────────
# FastMCP 子应用挂载
# 官方推荐：把 FastMCP 子应用以 Mount 方式嵌入，保持其原始根路径
# （/.well-known/*、/authorize、/token、/consent、/mcp）。
# 必须是 catch-all，放在所有具体路由之后。
# - user_middleware：由 Mount 自动生效，无需手动迁移。
# - lifespan：嵌套子应用的 lifespan 不会被外层自动运行，必须经
#   combine_lifespans(lifespan, mcp_app.lifespan) 合并（见上方 app 构造）。
#
# 为何只有 MCP 需要这两处额外装配？——router 与 mount 的 ASGI 语义不同：
# - 上方 app.include_router(...) 注册的是"同一个 app 内"的路由集合，天然共享
#   外层 lifespan / middleware / exception handler，无需额外接线。
# - app.mount("/", mcp_app) 挂载的 mcp_app 是 mcp.http_app() 产出的"独立
#   ASGI 子应用"，有自己的 Router / 中间件栈 / 异常处理：外层生命周期不会
#   代跑子应用 lifespan，子应用内抛出的异常也不会冒泡到外层 FastAPI 处理器。
# 因此上面合并 lifespan、下面注册 404 处理器都是 ASGI 嵌套语义的必然要求，
# 不是代码设计缺陷，改动时不要把这两步当冗余删除。
# ─────────────────────────────────────────────────────────────────────────
# 根级 catch-all Mount 会把未匹配请求交给 mcp_app，其 Router.not_found 在
# "app" in scope 时 raise HTTPException(404)，由子应用自身异常中间件处理，
# 外层 FastAPI 的 404 处理器无法拦截。此处仅在子应用上注册整数 404 处理器
# （不泛化到 StarletteHTTPException 全类），把默认 text/plain "Not Found"
# 统一为与 FastAPI 一致的 JSON 404；子应用内其他 HTTPException（如 /authorize
# 的 400）不受影响。
async def _mcp_json_404(request: Request, exc: Exception) -> JSONResponse:
    """让挂载的 MCP 子应用对未匹配路径返回与 FastAPI 一致的 JSON 404。"""
    return JSONResponse({"detail": "Not Found"}, status_code=404)


mcp_app.add_exception_handler(404, _mcp_json_404)

app.mount("/", mcp_app)


# ─────────────────────────────────────────────────────────────────────────
# CSP 响应头（纵深防御，限制外域资源加载 + 禁用内联事件外的脚本注入）
# ─────────────────────────────────────────────────────────────────────────
# 现状：base.html 含内联防闪烁脚本，需保留 'unsafe-inline'
# 外域资源：仅 <a href> 跳转（bgm.tv / github.com）与图片——时间线封面图
#           （lain.bgm.tv 或用户配置的图片反代）、发行说明与公告正文的图片
#           （GitHub 附件主机，见 release_markdown._CONTENT_IMG_HOSTS）；正文里
#           名单外主机的图片在清洗阶段改为链接，img-src 只放行这些固定主机。
# lain.bgm.tv 的封面地址使用 apex 域名；CSP 的 `*.lain.bgm.tv` 只匹配子域名，
# 不包含 apex 本身，故两个 host-source 都需放行（未配置图片反代时封面依赖此项）。
_CSP_DEFAULT_IMG_HOSTS = [
    "https://lain.bgm.tv",
    "https://*.lain.bgm.tv",
    # 发行说明 / 公告正文的图片来自 GitHub 附件，与清洗器的图片准入同一份名单
    *content_img_sources(),
]

# CSS 源码级数据里 netloc 允许的字符：字母数字 + 点 + 连字符（+ 可选用 ":" 端口与 IPv6 方括号）
_CSP_NETLOC_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:[]"
)


def _is_csp_safe_netloc(netloc: str) -> bool:
    """校验 netloc 是否可作为 CSP host-source：仅允许域名/IPv6/端口字面量。

    拒绝分号、引号、空格、@（userinfo）、控制字符等，防止配置值破坏整条
    CSP 策略（CSP 注入 / 指令吞并）。
    """
    if not netloc or not all(c in _CSP_NETLOC_CHARS for c in netloc):
        return False
    if netloc.startswith(":") or netloc.endswith(":") or netloc.startswith("["):
        # 端口不能悬空；IPv6 需成对括号包裹且包含 ":"（简化校验，防格式畸形）
        if netloc.startswith("["):
            return ":" in netloc and netloc.endswith("]")
        return False
    return True


def _build_csp_header() -> str:
    """构建 CSP 头：img-src 额外放行 Bangumi 图片 CDN 及已配置的图片反代域名。"""
    img_hosts = list(_CSP_DEFAULT_IMG_HOSTS)
    try:
        proxy = str(
            config_manager.get("dev", "bgm_image_proxy", fallback="") or ""
        ).strip()
        if proxy:
            parsed = urllib.parse.urlsplit(proxy)
            # 仅接受"scheme://主机[:端口]"：拒绝带路径/userinfo/畸形字符的值，
            # 防止配置值破坏整条 CSP 策略
            if (
                parsed.scheme in ("http", "https")
                and parsed.netloc
                and parsed.path in ("", "/")
                and _is_csp_safe_netloc(parsed.netloc)
            ):
                img_hosts.append(f"{parsed.scheme}://{parsed.netloc}")
    except ValueError:
        pass
    img_src = "'self' data: " + " ".join(img_hosts)
    return (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        f"img-src {img_src}; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'"
    )


@app.middleware("http")
async def csp_middleware(request: Request, call_next):
    """为所有 HTML 响应附加 Content-Security-Policy 头"""
    response = await call_next(request)
    # 仅对 HTML 页面附加，避免静态资源 / API JSON 误伤
    ctype = response.headers.get("content-type", "")
    if "text/html" in ctype:
        response.headers["Content-Security-Policy"] = _build_csp_header()
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
    return response


if __name__ == "__main__":
    # 配置Uvicorn日志
    uvicorn_logging_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "loggers": {
            "uvicorn": {
                "level": "DEBUG" if logger.debug_mode else "INFO",
            },
            "uvicorn.access": {
                "level": "WARNING",
            },
        },
    }

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        log_config=uvicorn_logging_config,
        access_log=False,  # 禁用Uvicorn的访问日志
    )
