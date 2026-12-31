"""
Trakt 测试配置和 fixture
"""

import asyncio
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch


def _set_attr(obj: object, name: str, value: object) -> None:
    """运行时注入动态属性（测试替身 / 单例重置）。

    这些属性（``_instance``、DatabaseManager 上的 trakt 测试替身、TraktClient
    的旧 ``_client``）在类型注解中并未声明，直接属性赋值会触发静态检查；
    用 ``object.__setattr__`` 保持原赋值语义，不改变 fixture 行为。
    """
    object.__setattr__(obj, name, value)


# ===== 在导入 app 模块前重定向 CONFIG_FILE =====
# 优先使用 git 跟踪的 config.example.ini 作为测试基线（安全、可复现），
# 避免 config.ini 中的本地配置（token、enabled=True、proxy 等）污染测试。
# config.ini 已加入 .gitignore（含敏感信息），仅在显式设置环境变量
# BS_TEST_USE_LOCAL_CONFIG=1 时才使用，便于本地调试真实场景。
_REPO_ROOT = Path(__file__).parent.parent
_ORIG_CONFIG_INI = _REPO_ROOT / "config.ini"
_ORIG_CONFIG_EXAMPLE = _REPO_ROOT / "config.example.ini"
_TEST_CONFIG_DIR = Path(tempfile.mkdtemp(prefix="bs_test_config_"))
_TEST_CONFIG_INI = _TEST_CONFIG_DIR / "config.ini"

_use_local_config = os.environ.get("BS_TEST_USE_LOCAL_CONFIG", "") == "1"
if _use_local_config and _ORIG_CONFIG_INI.exists():
    # 显式 opt-in：本地调试时使用真实 config.ini（含 token/proxy 等）
    shutil.copy2(_ORIG_CONFIG_INI, _TEST_CONFIG_INI)
elif _ORIG_CONFIG_EXAMPLE.exists():
    # 默认：使用 git 跟踪的 example，保证测试可复现
    shutil.copy2(_ORIG_CONFIG_EXAMPLE, _TEST_CONFIG_INI)
elif _ORIG_CONFIG_INI.exists():
    # 兜底：example 不存在时用 config.ini（不应发生，example 在 git 中）
    shutil.copy2(_ORIG_CONFIG_INI, _TEST_CONFIG_INI)
else:
    _TEST_CONFIG_INI.write_text("[bangumi]\n", encoding="utf-8")
os.environ["CONFIG_FILE"] = str(_TEST_CONFIG_INI)

# 强制禁用 bangumi-archive，避免 enabled=True 触发 BangumiArchive 单例在
# import 时启动后台索引构建线程（读取真实 658K 条 DB，耗时 100s+，卡死测试）。
# 需要 Archive 的测试应通过 monkeypatch 显式控制 config_manager.get 返回值。
# 此操作必须在任何 app 模块导入前完成，确保 config_manager 读到的是禁用状态。
import configparser  # noqa: E402

import pytest  # noqa: E402

_cfg = configparser.ConfigParser()
_cfg.read(_TEST_CONFIG_INI, encoding="utf-8")
# 隔离文件日志：测试期间禁止写入仓库根目录/用户配置中的 log.txt，避免测试输出
# 污染真实日志并在轮转时挤掉历史日志。需要验证文件日志的用例自行 patch 路径。
if not _cfg.has_section("dev"):
    _cfg.add_section("dev")
_cfg.set("dev", "log_file", "")
if not _cfg.has_section("bangumi-archive"):
    _cfg.add_section("bangumi-archive")
_cfg.set("bangumi-archive", "enabled", "false")
# 同样强制禁用 bangumi-replay，避免调度器在测试导入时启动定时任务
if not _cfg.has_section("bangumi-replay"):
    _cfg.add_section("bangumi-replay")
_cfg.set("bangumi-replay", "enabled", "false")
# 隔离 bangumi-data：使用临时目录下的极小缓存，避免 BangumiData 模块级单例
# 在导入/子进程中读取真实 8MB 缓存或超时后访问 unpkg 下载。
if not _cfg.has_section("bangumi-data"):
    _cfg.add_section("bangumi-data")
_cfg.set("bangumi-data", "use_cache", "true")
_cfg.set(
    "bangumi-data",
    "local_cache_path",
    str(_TEST_CONFIG_DIR / "bangumi_data_cache.json"),
)
with open(_TEST_CONFIG_INI, "w", encoding="utf-8") as _f:
    _cfg.write(_f)
(_TEST_CONFIG_DIR / "bangumi_data_cache.json").write_text(
    '{"items": []}', encoding="utf-8"
)

# 以下文件是手动运行的 CLI/基准脚本，不是 pytest 用例；避免收集期导入其依赖。
collect_ignore = [
    "test_archive_real_benchmark.py",
    "test_matching_comparison.py",
]


# ===== 事件循环兜底 =====
# pytest-xdist 并行（Windows + Python 3.9）下，同步测试可能被分到从未
# 创建事件循环的 worker 主线程；此类测试构造 asyncio.Lock()/Queue() 等
# 对象时会抛 "There is no current event loop"。autouse fixture 在每条测试
# setup 阶段确保 MainThread 存在可用循环；async 测试由 pytest-asyncio 的
# event_loop fixture 自行创建（set_event_loop 覆盖，不受影响）。
@pytest.fixture(autouse=True)
def _ensure_main_thread_loop():
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    yield


@pytest.fixture(autouse=True)
def _isolate_stdlib_logging_bridge():
    """测试结束恢复被接管的 stdlib/uvicorn logger，避免跨用例污染 caplog。"""
    yield
    try:
        from app.core.logging import uninstall_stdlib_logging_bridge

        uninstall_stdlib_logging_bridge()
    except Exception:
        pass


# ===== 隔离数据库：所有测试写入临时 data 目录，避免污染真实 data/sync_records.db =====
# 部分测试（如匹配失败路径）直接使用全局 database_manager 记录同步结果，
# 若未 mock 会写入项目根 data/sync_records.db。此处将全局单例整体重定向到
# 临时配置目录下的 data/，在 app 模块（service/api 等）被导入前完成，
# 确保后续所有 `from app.core.database import database_manager` 拿到的是测试实例。
import app.core.database as _database_module  # noqa: E402

_TEST_DB_PATH = str(_TEST_CONFIG_DIR / "data" / "sync_records.db")
_database_module.database_manager = _database_module.DatabaseManager(_TEST_DB_PATH)

from app.core.config import config_manager  # noqa: E402
from app.core.database import database_manager  # noqa: E402
from app.plugins.builtin.trakt.dto import TraktConfig  # noqa: E402

# ===== 场景装配（Composition Root）=====
# 必须在任何测试运行前、且在 CONFIG_FILE / DB 重定向等环境准备完成后执行：
# 静态装配 match 场景，使调度器等经 get_scenario("match") 取用运行时可用。
# import llm_assist 会触发其依赖链加载，故置于环境准备之后。
from app.services.scenarios import wire_scenarios  # noqa: E402

wire_scenarios()


@pytest.fixture
def test_db():
    """创建测试数据库连接"""
    # 创建临时数据库文件
    temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    temp_db.close()

    # 连接数据库
    conn = sqlite3.connect(temp_db.name)

    # 创建测试表结构
    cursor = conn.cursor()

    # 创建 trakt_config 表
    cursor.execute("""
        CREATE TABLE trakt_config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            access_token TEXT NOT NULL,
            refresh_token TEXT,
            expires_at INTEGER,
            enabled BOOLEAN DEFAULT 1,
            sync_interval TEXT DEFAULT '0 */6 * * *',
            last_sync_time INTEGER,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            UNIQUE(user_id)
        )
    """)

    # 创建 trakt_sync_history 表
    cursor.execute("""
        CREATE TABLE trakt_sync_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            trakt_item_id TEXT NOT NULL,
            media_type TEXT NOT NULL,
            watched_at INTEGER NOT NULL,
            synced_at INTEGER NOT NULL,
            task_id TEXT,
            UNIQUE(user_id, trakt_item_id, watched_at)
        )
    """)

    # 创建 sync_records 表（模拟现有表）
    cursor.execute("""
        CREATE TABLE sync_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            ori_title TEXT,
            season INTEGER,
            episode INTEGER,
            user_name TEXT,
            source TEXT,
            status TEXT,
            message TEXT,
            created_at INTEGER
        )
    """)

    conn.commit()

    yield temp_db.name

    # 清理
    conn.close()
    os.unlink(temp_db.name)


@pytest.fixture
def mock_database_manager(test_db):
    """模拟 database_manager 使用测试数据库"""
    with patch.object(database_manager, "db_path", test_db):
        # 添加测试方法到 database_manager
        def get_trakt_config(user_id):
            conn = sqlite3.connect(test_db)
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM trakt_config WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            conn.close()

            if row:
                return {
                    "id": row[0],
                    "user_id": row[1],
                    "access_token": row[2],
                    "refresh_token": row[3],
                    "expires_at": row[4],
                    "enabled": bool(row[5]),
                    "sync_interval": row[6],
                    "last_sync_time": row[7],
                    "created_at": row[8],
                    "updated_at": row[9],
                }
            return None

        def save_trakt_config(config):
            conn = sqlite3.connect(test_db)
            cursor = conn.cursor()

            now = int(time.time())
            if "id" in config:
                # 更新
                cursor.execute(
                    """
                    UPDATE trakt_config SET
                        access_token = ?,
                        refresh_token = ?,
                        expires_at = ?,
                        enabled = ?,
                        sync_interval = ?,
                        last_sync_time = ?,
                        updated_at = ?
                    WHERE id = ?
                """,
                    (
                        config["access_token"],
                        config.get("refresh_token"),
                        config.get("expires_at"),
                        1 if config.get("enabled", True) else 0,
                        config.get("sync_interval", "0 */6 * * *"),
                        config.get("last_sync_time"),
                        now,
                        config["id"],
                    ),
                )
            else:
                # 检查用户是否存在，存在则更新，不存在则插入
                cursor.execute(
                    "SELECT id FROM trakt_config WHERE user_id = ?",
                    (config["user_id"],),
                )
                existing = cursor.fetchone()

                if existing:
                    # 更新
                    cursor.execute(
                        """
                        UPDATE trakt_config SET
                            access_token = ?,
                            refresh_token = ?,
                            expires_at = ?,
                            enabled = ?,
                            sync_interval = ?,
                            last_sync_time = ?,
                            updated_at = ?
                        WHERE user_id = ?
                    """,
                        (
                            config["access_token"],
                            config.get("refresh_token"),
                            config.get("expires_at"),
                            1 if config.get("enabled", True) else 0,
                            config.get("sync_interval", "0 */6 * * *"),
                            config.get("last_sync_time"),
                            now,
                            config["user_id"],
                        ),
                    )
                else:
                    # 插入
                    cursor.execute(
                        """
                        INSERT INTO trakt_config (
                            user_id, access_token, refresh_token,
                            expires_at, enabled, sync_interval,
                            last_sync_time, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                        (
                            config["user_id"],
                            config["access_token"],
                            config.get("refresh_token"),
                            config.get("expires_at"),
                            1 if config.get("enabled", True) else 0,
                            config.get("sync_interval", "0 */6 * * *"),
                            config.get("last_sync_time"),
                            now,
                            now,
                        ),
                    )

            conn.commit()
            conn.close()
            return True

        def add_trakt_sync_history(history_data):
            conn = sqlite3.connect(test_db)
            cursor = conn.cursor()

            cursor.execute(
                """
                INSERT INTO trakt_sync_history (
                    user_id, trakt_item_id, media_type,
                    watched_at, synced_at, task_id
                ) VALUES (?, ?, ?, ?, ?, ?)
            """,
                (
                    history_data["user_id"],
                    history_data["trakt_item_id"],
                    history_data["media_type"],
                    history_data["watched_at"],
                    history_data["synced_at"],
                    history_data.get("task_id"),
                ),
            )

            conn.commit()
            conn.close()

        def get_trakt_sync_history(user_id, limit=100):
            conn = sqlite3.connect(test_db)
            cursor = conn.cursor()

            cursor.execute(
                """
                SELECT * FROM trakt_sync_history
                WHERE user_id = ?
                ORDER BY synced_at DESC
                LIMIT ?
            """,
                (user_id, limit),
            )

            rows = cursor.fetchall()
            conn.close()

            records = []
            for row in rows:
                records.append(
                    {
                        "id": row[0],
                        "user_id": row[1],
                        "trakt_item_id": row[2],
                        "media_type": row[3],
                        "watched_at": row[4],
                        "synced_at": row[5],
                        "task_id": row[6],
                    }
                )

            return {"records": records, "total": len(records)}

        # 临时替换方法（运行时注入的测试替身，DatabaseManager 上并无同名声明）
        _set_attr(database_manager, "get_trakt_config", get_trakt_config)
        _set_attr(database_manager, "save_trakt_config", save_trakt_config)
        _set_attr(database_manager, "add_trakt_sync_history", add_trakt_sync_history)
        _set_attr(database_manager, "get_trakt_sync_history", get_trakt_sync_history)

        yield database_manager


@pytest.fixture
def mock_config_manager():
    """模拟配置管理器"""
    with patch.object(config_manager, "get_trakt_config") as mock_get_config:
        mock_get_config.return_value = {
            "client_id": "test_client_id",
            "client_secret": "test_client_secret",
            "redirect_uri": "http://localhost:8000/api/trakt/auth/callback",
        }
        yield config_manager


@pytest.fixture
def mock_httpx_client():
    """模拟 httpx.AsyncClient"""
    mock_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_response.json = AsyncMock()
    mock_response.headers = {}

    mock_client.request = AsyncMock(return_value=mock_response)
    mock_client.aclose = AsyncMock()

    with patch("httpx.AsyncClient", return_value=mock_client):
        yield mock_client


@pytest.fixture
def sample_trakt_history():
    """创建示例 Trakt 观看历史数据"""
    return {
        "id": 123456,
        "watched_at": "2024-01-15T20:30:00.000Z",
        "action": "scrobble",
        "type": "episode",
        "episode": {"season": 1, "number": 5, "title": "Pilot", "ids": {"trakt": 123}},
        "show": {
            "title": "Example Show",
            "original_title": "Example Show Original",
            "ids": {"trakt": 456},
        },
    }


@pytest.fixture
def sample_trakt_config():
    """创建示例 Trakt 配置"""
    now = int(time.time())
    future = now + 3600  # 1小时后过期

    return TraktConfig(
        user_id="test_user",
        access_token="test_access_token",
        refresh_token="test_refresh_token",
        expires_at=future,
        enabled=True,
        sync_interval="0 */6 * * *",
        last_sync_time=now - 86400,  # 1天前
    )


@pytest.fixture
def mock_sync_service():
    """模拟同步服务"""
    mock_service = AsyncMock()
    mock_service.sync_custom_item_async = AsyncMock(return_value="test_task_id")
    mock_service.sync_custom_item = Mock()

    with patch("app.plugins.builtin.trakt.sync_service.sync_service", mock_service):
        yield mock_service


@pytest.fixture
def temp_dir(tmp_path):
    """创建临时目录"""
    return tmp_path


@pytest.fixture
def reset_singletons():
    """重置单例对象"""
    from app.core.config import config_manager
    from app.core.database import database_manager
    from app.core.security import security_manager

    # 重置单例（_instance 为类外动态属性，静态注解未声明；保持原赋值语义）
    _set_attr(config_manager, "_instance", None)
    _set_attr(database_manager, "_instance", None)
    _set_attr(security_manager, "_instance", None)

    yield

    # 清理
    _set_attr(config_manager, "_instance", None)
    _set_attr(database_manager, "_instance", None)
    _set_attr(security_manager, "_instance", None)


# 只有在没有安装 pytest-playwright 时才定义 event_loop
# pytest-playwright 会自动提供 event_loop fixture
try:
    import pytest_playwright  # noqa: F401

    # pytest-playwright 已安装，不定义 event_loop fixture
    HAS_PYTEST_PLAYWRIGHT = True
except ImportError:
    HAS_PYTEST_PLAYWRIGHT = False


if not HAS_PYTEST_PLAYWRIGHT:

    @pytest.fixture
    def event_loop():
        """为异步测试创建事件循环"""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        yield loop
        loop.close()


@pytest.fixture
async def mock_trakt_client():
    """创建模拟的 Trakt 客户端"""
    from app.plugins.builtin.trakt.client import TraktClient

    client = TraktClient(access_token="test_token")

    # 模拟内部客户端（_client 为历史命名，当前实现实际使用 _http）
    mock_client = AsyncMock()
    _set_attr(client, "_client", mock_client)
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_response.json = AsyncMock(return_value=[])
    mock_response.headers = {}
    mock_client.request = AsyncMock(return_value=mock_response)

    yield client

    # 清理
    _set_attr(client, "_client", None)


@pytest.fixture
def mock_time():
    """模拟时间函数"""
    with patch("time.time") as mock_time_func:
        mock_time_func.return_value = 1700000000  # 固定时间戳
        yield mock_time_func


@pytest.fixture(scope="session", autouse=True)
def clean_proxy_env():
    """
    在测试会话期间强制移除代理设置，防止本地开发环境污染测试。
    """
    proxies = [
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ]
    stash = {}

    # 备份并移除
    for key in proxies:
        if key in os.environ:
            stash[key] = os.environ.pop(key)

    yield

    # 恢复（可选，如果 scope 是 function 则必须恢复）
    for key, value in stash.items():
        os.environ[key] = value


@pytest.fixture(autouse=True)
def _speed_up_bangumi_rate_limit():
    """测试加速：把进程级 Bangumi API 令牌桶替换为高速率实例。

    令牌桶默认 1 req/s、burst=3，多个测试连续发请求会触发真实 sleep 拖慢套件。
    需要验证限速行为的测试（tests/utils/test_bangumi_rate_limit.py）会在用例内
    显式 reset 为注入假时钟的实例，不受此 fixture 影响。
    """
    from app.utils.bangumi_api.rate_limit import (
        RateLimiter,
        reset_bgm_rate_limiter,
    )

    reset_bgm_rate_limiter(RateLimiter(rate=1_000_000.0, burst=1_000_000))
    yield
    reset_bgm_rate_limiter(RateLimiter(rate=1_000_000.0, burst=1_000_000))


@pytest.fixture(autouse=True)
def _clear_llm_match_active_runs():
    """测试隔离：清空 LLM 匹配调度器的进程级 active run 集合。

    ``llm_match_scheduler._active_run_ids`` 是模块级进程状态，测试中预置或
    残留会跨用例、跨测试模块污染（导致恢复扫描被误跳过）。此处统一在每条
    测试前后清空，与 ``_speed_up_bangumi_rate_limit`` 等全局 fixture 风格一致。
    """
    from app.plugins.builtin.llm_match.scheduler import _clear_active_runs

    _clear_active_runs()
    yield
    _clear_active_runs()


@pytest.fixture(autouse=True)
def _reset_agent_run_notified_cache():
    """测试隔离：清空 agent_run_failed 的进程内去重缓存。

    ``notifier_helpers`` 的 run_id 级 LRU 缓存是模块级进程状态；多个用例
    复用同一 run_id 时会被去重跳过，统一在每条测试前后清空。
    """
    from app.services.base.notifier_helpers import _reset_run_notified_cache

    _reset_run_notified_cache()
    yield
    _reset_run_notified_cache()


@pytest.fixture(autouse=True)
def _isolate_archive_shortcut(monkeypatch):
    """每个测试默认禁用全局 archive_shortcut，避免用户 config.ini 中
    bangumi-archive.enabled=True 通过 conftest 复制污染测试。

    conftest 启动时从用户 config.ini 复制测试配置，若用户启用了 Archive，
    BangumiApi() 初始化会调 reload_config() 读到 enabled=true 触发短路，
    导致不关心 Archive 的测试（如 test_bangumi_api 的 JSON 错误分支）
    命中本地 Archive 数据而非走 mock 的 API。

    需要 Archive 的测试（test_archive_shortcut.py）会显式 mock _archive
    或创建局部 ArchiveShortcut 实例，不依赖全局单例的 reload_config。
    """
    from app.plugins.builtin.bangumi_archive.api_shortcut import archive_shortcut

    archive_shortcut.set_enabled(False)
    # mock reload_config 为 noop，防止 BangumiApi.init() 重新读取 config 启用
    monkeypatch.setattr(archive_shortcut, "reload_config", lambda: None)
    yield


@pytest.fixture(autouse=True)
def _restore_injectable_singletons():
    """保存和恢复 Injectable 单例（mapping_service / notification_service），
    避免 test_container 等测试调用 reset_*_service() 后 _injectable 重建新实例，
    导致后续测试中 ``from ... import mapping_service`` 获取的旧实例与
    step 内部延迟导入获取的新实例不一致（patch.object 作用于旧实例无效）。
    """
    from app.services.mapping_service import (
        _injectable as _ms_inj,
    )
    from app.services.notification_service import (
        _injectable as _ns_inj,
    )

    _saved = (
        _ms_inj._instance,
        _ms_inj._loaded,
        _ns_inj._instance,
        _ns_inj._loaded,
    )
    yield
    (
        _ms_inj._instance,
        _ms_inj._loaded,
        _ns_inj._instance,
        _ns_inj._loaded,
    ) = _saved


# ===== MCP 嵌入测试共享打桩 =====
# test_mcp_embed.py / test_main_mcp.py 共用：进入 TestClient 时打桩 lifespan
# 中的外部依赖（打印、映射、调度器、后台任务等），避免测试触发真实 IO。
@contextmanager
def _embed_mocks():
    """为 MCP 嵌入测试打桩 lifespan 中的外部依赖（共享实现）。

    注意：``app.main.config_manager.get_bangumi_configs`` 并非死桩——启动流程中
    ``app.core.accounts.migrate_ini_accounts_to_db()`` 会间接调用它（实测确认），
    故保留该 patch。
    """
    defaults = {
        "app.main.startup_info.print_info": {},
        "app.main.startup_info.print_separator": {},
        "app.main.startup_info.print_success": {},
        "app.main.startup_info.print_error": {},
        "app.main.startup_info.print_startup_complete": {},
        "app.main.config_manager.get_bangumi_configs": {"return_value": {}},
        "app.main.mapping_service.get_all_mappings": {"return_value": {}},
        "app.main.ensure_feiniu_startup_watermark": {},
        "app.main.database_manager.cleanup_pending_sync_queue": {},
        "app.main.config_manager.get_scheduler_config": {
            "return_value": {"startup_delay": 0}
        },
        "app.main.register_schedulers": {},
        "app.main.scheduler_registry.start_all": {"new": AsyncMock()},
        "app.main.scheduler_registry.stop_all": {"new": AsyncMock()},
        "asyncio.sleep": {"new": AsyncMock()},
    }
    with ExitStack() as stack:
        for path, kw in defaults.items():
            stack.enter_context(patch(path, **kw))
        yield


@pytest.fixture
def embed_mocks():
    """返回可 ``with`` 的上下文管理器，打桩 MCP 嵌入测试的 lifespan 外部依赖。"""
    return _embed_mocks


# Playwright 测试配置
if HAS_PYTEST_PLAYWRIGHT:
    import subprocess
    import time

    @pytest.fixture(scope="session")
    def test_server():
        """启动测试服务器"""
        import os
        import signal
        import sys

        # 切换到项目根目录
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        os.chdir(project_root)

        # 启动服务器
        env = os.environ.copy()
        env["PYTHONPATH"] = project_root

        # 使用 sys.executable 确保使用正确的 Python 解释器
        # stdout/stderr 用 DEVNULL 避免 PIPE 缓冲区满导致进程阻塞
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--no-access-log",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # 等待服务器启动
        max_wait = 30
        for _ in range(max_wait):
            try:
                import httpx

                response = httpx.get("http://127.0.0.1:8000/health", timeout=1)
                if response.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            process.kill()
            raise RuntimeError("Test server failed to start")

        yield "http://127.0.0.1:8000"

        # 关闭服务器
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
