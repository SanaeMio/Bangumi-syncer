"""fongmi 局域网设备发现与 /media 轮询

参考 fongmi 官方 docs/LOCAL.md：
- 端口范围 9978-9998（NanoHTTPD），默认 9978
- GET /device → {uuid, name, ip, type, version, ...}
- GET /media  → {state, speed, title, artist, artwork, url, duration, position}

注：/media 端点为 fongmi 扩展，原版 TVBoxOSC 谱系不支持，故本驱动仅适用于
fongmi 及其 fork（TV-K、OK影视、WebHomeTV 等）。
"""

from __future__ import annotations

import asyncio
import re

import httpx

from app.core.logging import logger
from app.plugins.builtin.fongmi.models import FongmiDevice, FongmiWatchRecord
from app.utils.episode_title import has_episode_marker, parse_season_episode
from app.utils.http_base import AsyncHttpClient
from app.utils.media_type_detector import MOVIE_KEYWORD_RE as _MOVIE_KEYWORD_RE
from app.utils.title_patterns import YEAR_TOKEN

# 端口与超时
PORT_START = 9978
PORT_END = 9998
_DEFAULT_PORT = 9978
_HTTP_TIMEOUT = 3.0  # /media 请求超时
_PROBE_TIMEOUT = 0.3  # /device 探测超时（局域网内足够）
_DISCOVER_SEMAPHORE = 100  # 网段扫描并发上限

# 直播流标记（Long.MIN_VALUE）
_LONG_MIN = -9223372036854775808

# ===== 集号/季号解析 =====
#
# 解析实现统一在 app.utils.episode_title（各源共用同一套优先级、词边界与上界）。
# 这里只保留 parse_episode_info 这个历史入口名 —— 它是 parse_season_episode 的
# 二参数特例：/media 只有 url 与 artist 两个字段可用，且文本顺序即优先级。


def parse_episode_info(url: str, artist: str) -> tuple[int, int]:
    """从 /media 的 url 与 artist 解析 (season, episode)。

    方案 B：S01/S00/无标记 → season=1；仅 S>1 或「第二季」「Season 2」→ season>1。
    集号优先级：SxxExx > EP/Exx > 第N集 > #N > [N] > 文件名兜底，见
    :func:`app.utils.episode_title.parse_season_episode`。
    """
    return parse_season_episode(url, artist)


# ===== fongmi 媒体类型判定（文件名结构优先） =====

# 电影常见容器/命名特征：无季集结构且带年份、或含 4K/BluRay 等单片标记。
# 年份词元来自 title_patterns.YEAR_TOKEN；这里额外要求前后是文件名分隔符，
# 否则「12020」这类串也会被当成年份。捕获组改非捕获（调用方只取真值）。
_MOVIE_YEAR_RE = re.compile(rf"(?:^|[\s._\-\[(]){YEAR_TOKEN}(?:[\s._\-\])]|$)")
# 多集/合集标记：出现"第N集""EP..-EP.."或明显的范围，说明是剧集
_MULTI_EP_RE = re.compile(
    r"[Ee][Pp]?\s*\d{1,3}\s*[-~]\s*[Ee]?[Pp]?\s*\d{1,3}"  # EP01-12
    r"|第\s*\d{1,3}\s*[-~]\s*\d{1,3}\s*[集话話]"  # 第1-12集
    r"|(?:全集|合集|全\s*\d{1,3}\s*[集话話])"
)

# 时长证据：≥70 分钟的单文件几乎不可能是「某部剧的单集」，而 OVA/SP/单集
# 普遍在 70 分钟以内 —— 物理时长比文件名命名习惯更可信。
# fongmi /media 的 duration 单位为毫秒（ExoPlayer 约定）。
_MOVIE_MIN_DURATION_MS = 70 * 60 * 1000


def detect_media_type_from_media(
    url: str, artist: str | None, duration_ms: float | None = None
) -> str:
    """从 fongmi 的 url / artist / duration 判定媒体类型（文件名结构优先）。

    fongmi 是**唯一没有类型字段**的源（播放器只推 title/url/artist/duration），
    因此必须从文件名与时长推断。历史实现只做关键词扫描，准确率低：
    「特别篇」被当作 OVA、「真人」被当作三次元等。

    改为**结构化信号优先**：

    1. **有季集结构**（``S01E05`` / ``EP05`` / ``第5集`` / ``#5`` / ``[05]``）
       → ``episode`` —— 这是最强的信号：单集文件必然属于剧集。
    2. **有范围/合集标记**（``EP01-12`` / ``全集``）→ ``episode``
       （合集仍属剧集，交由后续跨季/集数解析处理）
    3. **命中电影关键词**（剧场版/劇場版/电影/Movie/Film）→ ``movie``
    4. **无季集结构 + 物理时长证据**：
       - 时长 ≥70 分钟 → ``movie``：长文件几乎不可能是单集（OVA/SP/单集
         普遍 ≤70 分钟），这是比命名习惯更可信的物理证据；
       - 时长 <70 分钟 → 不再依据年份判 ``movie``：短时长证伪「带年份=电影」
         的单片命名推断（带年份的 OVA/SP 是旧规则的主要误判源）；
       - 时长未知（取不到 / 非法 / 直播流）→ 退回命名习惯：带年份 → ``movie``。
    5. 其余 → ``episode``（保守默认，与历史行为一致）

    这样 ``[1.11GB] 201- 201 4K V2.mkv`` 会因 ``[201]`` 之外无季集结构、
    且带 ``4K`` 而落到默认 episode（国漫大集数），
    而 ``S01E081`` 明确判 episode，``劇場版/mugen_train.mp4`` 判 movie，
    无任何命名信号的 106 分钟电影文件（``君の名は.mkv``）也能凭时长判 movie。

    Returns:
        ``movie`` / ``episode``。fongmi **不细分 OVA/OAD** —— 文件名里没有
        可靠信号（``OVA``/``特别篇`` 既可能是 OVA 也可能是电视特别篇），
        而 OVA 与 episode 在下游**无控制流差异**，故不做无依据的细分。
    """
    sources = [s for s in (url or "", artist or "") if s]

    # 1. 季集结构 → 剧集（最强信号）
    for text in sources:
        if has_episode_marker(text):
            return "episode"

    # 2. 范围/合集标记 → 剧集
    for text in sources:
        if _MULTI_EP_RE.search(text):
            return "episode"

    # 3. 电影关键词 → movie
    for text in sources:
        if _MOVIE_KEYWORD_RE.search(text):
            return "movie"

    # 4. 无季集结构 + 物理时长证据（duration 为毫秒，见 _MOVIE_MIN_DURATION_MS）
    duration_known = (
        isinstance(duration_ms, (int, float))
        and not isinstance(duration_ms, bool)
        and duration_ms > 0
    )
    if duration_known:
        if duration_ms >= _MOVIE_MIN_DURATION_MS:
            return "movie"
    else:
        # 时长未知时退回命名习惯：带年份 → movie（单片命名习惯）
        for text in sources:
            if _MOVIE_YEAR_RE.search(text):
                return "movie"

    # 5. 保守默认
    return "episode"


# ===== 设备发现与探测 =====


def _is_fongmi_device_info(info: dict) -> bool:
    """判断 /device 返回是否像 fongmi 设备"""
    return any(k in info for k in ("uuid", "name", "ip"))


def _build_device(ip: str, port: int, info: dict) -> FongmiDevice:
    """从 /device 响应构造 FongmiDevice"""
    return FongmiDevice(
        ip=ip,
        port=port,
        uuid=str(info.get("uuid", "")),
        name=str(info.get("name", ip)),
        device_type=int(info.get("type", 0) or 0),
        version=str(info.get("version", "")),
    )


async def _probe_device(
    client: AsyncHttpClient, ip: str, port: int
) -> tuple[dict | None, str | None]:
    """探测单个 ip:port 的 /device 端点。

    返回 (info, error)：成功时 (info, None)，失败时 (None, 原因)。
    """
    try:
        resp = await client.get(f"http://{ip}:{port}/device", timeout=_PROBE_TIMEOUT)
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        info = resp.json()
        if isinstance(info, dict) and _is_fongmi_device_info(info):
            return info, None
        return None, "非 fongmi 设备"
    except (httpx.HTTPError, ValueError) as e:
        return None, str(e) or type(e).__name__


async def _probe_ports(
    client: AsyncHttpClient, ip: str, ports: list[int]
) -> tuple[int, dict] | None:
    """并行探测指定 IP 的多个端口，返回第一个命中的 (port, info)"""

    async def _one(p: int) -> tuple[int, dict] | None:
        info, _ = await _probe_device(client, ip, p)
        return (p, info) if info else None

    tasks = [asyncio.create_task(_one(p)) for p in ports]
    for result in await asyncio.gather(*tasks, return_exceptions=True):
        if isinstance(result, BaseException):
            if not isinstance(result, Exception):
                raise result
            continue
        if isinstance(result, tuple):
            return result
    return None


async def discover_devices(
    subnet: str, base_client: AsyncHttpClient | None = None
) -> list[FongmiDevice]:
    """扫描网段（如 192.168.1）的默认端口 9978，发现 fongmi 设备。

    只探测 9978（254 次），不扫全端口范围。非标端口设备请在 devices 配置中指定 ip:port。
    日志策略：info 仅输出汇总 + 成功设备列表；debug 额外输出失败 IP 详情。
    """
    if not subnet:
        return []

    own_client = base_client is None
    client = (
        base_client
        or AsyncHttpClient(
            label="Fongmi",
            limits=httpx.Limits(max_connections=300, max_keepalive_connections=50),
            max_retries=0,
        )
        .prefix("📡")
        .silent_failure()
        .silent_request()  # 批量扫描 254 IP，避免逐条请求日志噪声
    )
    found: list[FongmiDevice] = []
    failures: list[str] = []  # 收集失败 IP 的原因，用于 debug 汇总

    async def _check(ip: str) -> FongmiDevice | None:
        info, err = await _probe_device(client, ip, _DEFAULT_PORT)
        if info:
            return _build_device(ip, _DEFAULT_PORT, info)
        if err:
            failures.append(f"{ip}:{_DEFAULT_PORT} → {err}")
        return None

    try:
        sem = asyncio.Semaphore(_DISCOVER_SEMAPHORE)

        async def _bounded(ip: str) -> FongmiDevice | None:
            async with sem:
                return await _check(ip)

        tasks = [asyncio.create_task(_bounded(f"{subnet}.{i}")) for i in range(1, 255)]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, FongmiDevice):
                found.append(r)
            elif isinstance(r, BaseException):
                if not isinstance(r, Exception):
                    raise r
                failures.append(f"未知异常: {r}")
    finally:
        if own_client:
            await client.aclose()

    # ===== 合并日志输出 =====
    if found:
        device_list = ", ".join(f"{d.ip}:{d.port}({d.name})" for d in found)
        logger.info(
            f"fongmi 设备发现：网段 {subnet}.0/24 扫描完成，"
            f"找到 {len(found)} 台设备 → {device_list}"
        )
    else:
        logger.info(f"fongmi 设备发现：网段 {subnet}.0/24 扫描完成，未发现设备")

    if failures:
        # 局域网扫描时绝大多数 IP 无设备响应是预期行为，
        # 逐条打印 254 行 ConnectTimeout 噪声过大。
        # 按错误类型分组汇总，每类仅展示最多 3 个示例 IP，保留可观测性的同时大幅降噪。
        def _short_err(msg: str) -> str:
            # 形如 "192.168.10.5:9978 → ConnectTimeout"，取 → 之后的错误类型
            return msg.split("→", 1)[-1].strip() if "→" in msg else msg

        err_groups: dict[str, list[str]] = {}
        for msg in failures:
            err_groups.setdefault(_short_err(msg), []).append(msg)

        summary_parts = [f"{err}×{len(ips)}" for err, ips in err_groups.items()]
        sample_lines: list[str] = []
        for err, ips in err_groups.items():
            samples = ", ".join(ips[:3])
            extra = f" 等 {len(ips)} 个" if len(ips) > 3 else ""
            sample_lines.append(f"  [{err}] {samples}{extra}")

        logger.debug(
            f"fongmi 设备发现：{len(failures)} 个目标探测失败"
            f"（{'; '.join(summary_parts)}）\n" + "\n".join(sample_lines)
        )
    return found


async def parse_device_entry(
    entry: str, base_client: AsyncHttpClient | None = None
) -> FongmiDevice | None:
    """解析手动配置的单个设备入口（ip 或 ip:port），查询 /device 补全信息。

    指定端口则只探测该端口；未指定则默认端口 9978 优先，未命中再并行扫其余端口。
    """
    entry = (entry or "").strip()
    if not entry:
        return None

    host = entry
    port = 0
    if ":" in entry:
        parts = entry.rsplit(":", 1)
        if parts[1].isdigit():
            host, port_str = parts
            port = int(port_str)

    own_client = base_client is None
    client = (
        base_client
        or AsyncHttpClient(label="Fongmi", max_retries=0).prefix("📡").silent_failure()
    )
    try:
        # 指定端口或默认端口 9978：单次探测
        target_port = port or _DEFAULT_PORT
        info, err = await _probe_device(client, host, target_port)
        if info:
            logger.debug(f"fongmi 设备探测成功：{host}:{target_port}")
            return _build_device(host, target_port, info)
        if port:
            logger.debug(f"fongmi 设备探测失败：{host}:{target_port} → {err}")
            return None

        # 默认端口未命中，并行探测其余端口
        logger.debug(
            f"fongmi 设备默认端口未命中：{host}:{target_port} → {err}，开始扫描其余端口"
        )
        other_ports = [p for p in range(PORT_START, PORT_END + 1) if p != _DEFAULT_PORT]
        hit = await _probe_ports(client, host, other_ports)
        if hit:
            logger.debug(f"fongmi 设备探测成功（非标端口）：{host}:{hit[0]}")
            return _build_device(host, hit[0], hit[1])
        logger.debug(f"fongmi 设备探测失败：端口 {PORT_START}-{PORT_END} 全部未命中")
    finally:
        if own_client:
            await client.aclose()
    return None


# ===== /media 拉取与解析 =====


async def fetch_media(device: FongmiDevice, client: AsyncHttpClient) -> dict | None:
    """获取单台设备的 /media 播放状态"""
    try:
        resp = await client.get(
            f"http://{device.ip}:{device.port}/media", timeout=_HTTP_TIMEOUT
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def media_is_complete(media: dict, min_percent: int) -> bool:
    """判断 /media 是否达到「看完」条件

    - duration 为正且 position/duration >= min_percent/100
    - 直播流（duration <= 0 或 Long.MIN_VALUE）不视为完成
    """
    if not media or not media.get("title"):
        return False
    duration = media.get("duration", 0) or 0
    if duration <= 0 or duration == _LONG_MIN:
        return False
    position = media.get("position", 0) or 0
    if position <= 0:
        return False
    return (position / duration) >= (min_percent / 100.0)


def media_to_record(device: FongmiDevice, media: dict) -> FongmiWatchRecord | None:
    """将 /media 转为 FongmiWatchRecord（仅提取字段，不判断是否完成）

    fongmi 无类型字段，媒体类型由**文件名结构 + 物理时长**判定（见
    :func:`detect_media_type_from_media`）：
    - 电影：season=1, episode=1, is_movie=True
    - 剧集：season/episode 由 :func:`parse_episode_info` 解析
    """
    title = (media.get("title") or "").strip()
    if not title:
        return None
    url = str(media.get("url") or "")
    artist = media.get("artist")
    artist_s = str(artist) if artist else None

    # 文件名结构优先的类型判定（替代旧的关键词扫描）
    detected_type = detect_media_type_from_media(url, artist_s, media.get("duration"))
    is_movie = detected_type == "movie"
    if is_movie:
        season, episode = 1, 1
    else:
        season, episode = parse_episode_info(url, artist_s or "")
    return FongmiWatchRecord(
        device_ip=device.ip,
        device_name=device.name,
        title=title,
        episode=episode,
        season=season,
        episode_url=url,
        artist=artist_s,
        release_date="",
        is_movie=is_movie,
        media_type=detected_type,
        # /media response 关键字段（过滤 artwork 二进制 URL）
        raw_media={
            "title": title,
            "artist": artist_s,
            "url": url,
            "duration": media.get("duration"),
            "position": media.get("position"),
            "state": media.get("state"),
            "speed": media.get("speed"),
        },
    )


def media_to_debug_dict(device: FongmiDevice, media: dict | None) -> dict:
    """将 /media 转为调试展示用的 dict（含解析后的集号与进度百分比）"""
    base = {
        "device_ip": device.ip,
        "device_port": device.port,
        "device_name": device.name,
    }
    if not media:
        return {**base, "media": None}

    url = str(media.get("url") or "")
    artist = media.get("artist")
    artist_s = str(artist) if artist else ""
    is_movie = (
        detect_media_type_from_media(url, artist_s or None, media.get("duration"))
        == "movie"
    )
    if is_movie:
        season, episode = 1, 1
    else:
        season, episode = parse_episode_info(url, artist_s)
    duration = media.get("duration", 0) or 0
    position = media.get("position", 0) or 0
    percent = 0.0
    if duration > 0 and duration != _LONG_MIN and position > 0:
        percent = round(position / duration * 100, 1)
    return {
        **base,
        "media": {
            "state": media.get("state"),
            "title": (media.get("title") or "").strip(),
            "url": url,
            "artist": artist_s,
            "duration": duration,
            "position": position,
            "percent": percent,
            "is_movie": is_movie,
            "parsed_season": season,
            "parsed_episode": episode,
        },
    }


async def fetch_completed_records(
    devices: list[FongmiDevice], min_percent: int
) -> list[FongmiWatchRecord]:
    """并行拉取所有设备的 /media，返回达到「看完」条件的观看记录"""
    if not devices:
        return []
    records: list[FongmiWatchRecord] = []
    async with AsyncHttpClient(label="Fongmi", max_retries=0).prefix("📡") as client:
        tasks = [fetch_media(d, client) for d in devices]
        media_list = await asyncio.gather(*tasks, return_exceptions=True)
        for device, media in zip(devices, media_list, strict=True):
            if isinstance(media, BaseException):
                if not isinstance(media, Exception):
                    raise media
                continue
            if not media:
                continue
            if not media_is_complete(media, min_percent):
                continue
            rec = media_to_record(device, media)
            if rec:
                records.append(rec)
    return records


async def fetch_all_media_status(devices: list[FongmiDevice]) -> list[dict]:
    """并行拉取所有设备的 /media 当前状态（不过滤完成），返回调试展示用 dict 列表"""
    if not devices:
        return []
    async with AsyncHttpClient(label="Fongmi", max_retries=0).prefix("📡") as client:
        tasks = [fetch_media(d, client) for d in devices]
        media_list = await asyncio.gather(*tasks, return_exceptions=True)
    for media in media_list:
        if isinstance(media, BaseException) and not isinstance(media, Exception):
            raise media
    return [
        media_to_debug_dict(d, m if isinstance(m, dict) else None)
        for d, m in zip(devices, media_list, strict=True)
    ]
