---
title: ⚙️ 配置系统
order: 4
---

# ⚙️ 配置系统

应用配置采用 INI 格式（`config.ini`，查找顺序见 [开发文档首页](./index#配置文件查找顺序)），`app/core/config_schema.py` 中的 `SectionMeta` 注册表是所有配置段元数据的**单一真相源**。

::: info Bangumi 账号已迁出 INI
Bangumi 账号（含 OAuth 令牌与媒体服务器用户名映射）统一存储在 SQLite `bangumi_accounts` 表中，访问入口为 **`app/core/accounts.py`**（如 `get_primary_bangumi_config()`、`get_bangumi_config_for_user()`、`list_bangumi_configs()`）。`ConfigManager` 不再提供 `get_primary_bangumi_config()`。INI 中的 `[bangumi]` 段仅作旧版迁移来源保留。
:::

## ConfigManager

`app/core/config.py` 对 `ConfigParser` 做线程安全封装，常用接口：

| 方法 | 用途 |
| --- | --- |
| `get(section, option, fallback=...)` | 读取单个配置项（敏感字段自动解密） |
| `get_section(section)` | 读取整段为 `dict` |
| `get_<domain>_config()` | 聚合读取（如 `get_feiniu_config()`、`get_fongmi_config()`、`get_trakt_config()`、`get_scheduler_config()`、`get_llm_config()`、`get_sync_llm_match_config()`、`get_summary_configs()`） |
| `get_raw_snapshot()` | 原始存储值快照（不解密），用于热重载差异比较 |
| `get_all_config()` | 读取全量配置 |
| `save_config()` / `reload_config()` | 保存 / 重新加载并通知监听器 |
| `restore_config_from_file(source_path)` | 校验备份文件并在锁内原子替换重载 |
| `is_config_degraded()` | 配置解析失败且无可用备份时是否处于降级态 |

**损坏自动恢复**：成功加载/保存后会维护 `config.ini.last_good.ini`；解析失败时优先从 last-good 恢复并留存 `config.ini.corrupt.bak`（兼容扫描历史 `config_backups/*.ini`）。若无可用备份则进入降级态，此时 `SecurityManager` 不会写入默认认证覆盖原文件。

---

## SectionMeta 与 FieldMeta 注册表

`app/core/config_schema.py` 的 `SECTIONS` 字典登记所有段元数据：

```python
"feiniu": SectionMeta(
    name="feiniu",
    display_name="飞牛影视",
    order=100,
    scheduler_id="feiniu",
    env_overrides={"db_path": "FEINIU_DB_PATH"},
    fields=(
        FieldMeta(name="min_percent", default=85),
        FieldMeta(name="sync_interval", default="*/15 * * * *"),
    ),
),
```

| `SectionMeta` 字段 | 类型 | 作用 |
| --- | --- | --- |
| `name` | `str` | INI 段名（如 `"bangumi-archive"`） |
| `display_name` | `str` | 配置页展示名 |
| `order` | `int` | 前端 TOC 与卡片排序权重（越小越靠前） |
| `is_multi_instance` | `bool` | 多实例段（如 `notify-webhook-1`、`summary-daily`） |
| `is_account_section` | `bool` | 历史多账号段标记（`bangumi-{username}`；非账号的 `bangumi-*` 段置 `False`） |
| `sensitive_fields` | `frozenset[str]` | 敏感字段集合，写入 INI 时自动加密、读取时自动解密 |
| `scheduler_id` | `str \| None` | 关联调度器 id，配置保存后自动联动 |
| `notification_types` | `tuple[str, ...]` | 关联通知类型（供 `NotificationRegistry` 联动） |
| `env_overrides` | `dict[str, str]` | `{option: ENV_VAR}` Docker 环境变量覆盖映射 |
| `visible_in_ui` | `bool` | 是否在「配置管理」页以表单展示（默认 `True`） |
| `hidden_reason` | `str` | `visible_in_ui=False` 时**必填**：说明用户实际在哪里配置 |
| `manual_keys` | `dict[str, str]` | 段可见但个别键不做表单入口时，逐键说明原因 |
| `restart_required_fields` | `tuple[str, ...]` | 修改后需重启进程才完全生效的 option 名 |
| `fields` | `tuple[FieldMeta, ...]` | 字段默认值与布尔语义列表 |

### FieldMeta 布尔与默认值语义

| 参数 | 含义 | 适用场景 |
| --- | --- | --- |
| `default=...` | 字段缺失或空串时回填的默认值（须与后端兜底常量一致） | 数值、字符串 |
| `default_true=True` | 仅当显式 `false` 时取消勾选（缺失视为 `true`） | 默认开启的开关 |
| `loose_true=True` | 宽松匹配字符串 `'true'`（缺失视为 `false`） | INI 中字符串存储的开关 |

### 新增配置项三件套守卫

`tests/test_config_schema.py::TestConfigCoverage` 强制校验（细则见根目录 `AGENTS.md`「新增配置项」）：

1. `config.example.ini` 写入段、键与说明注释；
2. `docs/` 用户文档出现该键名；
3. `SectionMeta` 登记并在 `templates/config/` 提供表单字段（否则必须用 `visible_in_ui=False` + `hidden_reason` 或 `manual_keys` 显式说明）。

---

## 敏感字段加密

`app/core/config_secret_crypto.py` 基于 Fernet 实现透明加解密（密文带 `BGS1:` 前缀，密钥由 `[auth] secret_key` 经 HKDF 派生）。只需把字段名加入 `SectionMeta.sensitive_fields`，读写 INI 时会自动处理。

---

## 热重载运行时（`config_runtime.py`）

Web 保存、外部手改 `config.ini` 与还原点导入统一经 `app/services/config_runtime.py::ConfigRuntime` 协调（按配置版本号与快照去重，避免重复触发副作用）：

- **调度器**：`apply_config_by_section`（按段联动）与 `apply_global_scheduler_config`（`[scheduler]` 时区变更重建、超时等仅刷新缓存）。
- **通知渠道**：`notify-*` 变更触发 `notification_service.load_channels_from_config()`。
- **LLM 与 Archive**：`llm` / `dev` / `summary` 变更重置 LLM 客户端；`dev` 变更触发 `bangumi_archive.reload_config()`。
- **Summary / Auth / 飞牛**：`summary` 变更调用 `summary_scheduler.apply_config_after_save()`；`auth` 凭证变更重载认证并清空会话；`feiniu.enabled` 切换时设置或清除同步起点水位。
- **启动期固化项**：`web.base_path`、`scheduler.startup_delay`、`scheduler.max_concurrent_syncs`（由 `restart_required_fields` 标注并下发前端提示）。

---

## 还原点（Restore Point）

`app/services/restore_point_service.py` 与 `app/api/restore_point.py` 提供整包导出、校验与原子导入：

- **打包内容**：`manifest.json`（版本/sha256/摘要）、`config/config.ini`、`config/bangumi_mapping.json`、`data/sync_records.db`、MCP RSA 密钥、`browser/preferences.json`（前端偏好白名单）。
- **安全校验**：白名单解压、防路径穿越与符号链接、sha256 校验、INI 解析校验、SQLite `PRAGMA integrity_check`、浏览器偏好格式与体积校验。
- **原子导入**：先保存回滚快照 → 停调度器 → 原子替换配置/映射/密钥/数据库（锁内替换并重跑 schema 迁移与 `_ensure_table`）→ `apply_full_reload(clear_sessions=True)` → 重启调度器；失败自动回滚。
