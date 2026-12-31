"""BangumiData 标题匹配 Mixin

职责：
- 根据标题/原始标题/发布日期/季度查找 bangumi_id
- 精确索引匹配 + 线性扫描模糊匹配
- 标题相似度计算、日期差异、关键字符校验
- 搜索调试接口

所有方法通过 self. 访问其他 mixin（CacheMixin 提供 _parse_data 等），
由 __init__.py 中的 BangumiData 组合类统一持有实例状态。
"""

from __future__ import annotations

import re
from datetime import datetime
from functools import lru_cache

from rapidfuzz import fuzz

from app.core.config_schema import DEFAULT_MATCH_CONFIDENCE_THRESHOLD
from app.core.logging import logger
from app.utils.media_type_detector import detect_media_type
from app.utils.season_suffix import SCOPE_BANGUMI_DATA, strip_season_markers
from app.utils.season_title import extract_explicit_season, extract_season_candidates

# 日期解析记忆化：bangumi-data 的 begin 是条目常量，但 _calculate_match_info
# 会对每条候选重复调用 strptime（8.8k 条目 × 2 次 30/120 天判定 ≈ 每次查询 3.5 万次），
# 实测占全表扫描耗时的 ~78%。strptime 是纯函数，记忆化不改变任何匹配语义，
# 仅避免在常量上反复解析（Windows 上还会连带触发 setlocale/getlocale）。
_DATE_PARSE_CACHE_SIZE = 8192

# 日期容差（天）。仅用于 bangumi-data 单层匹配，与 step 层的
# DATE_GUARD_REJECT_DAYS（365，硬校验拒绝）是不同语义，勿合并：
# - 精确索引命中时，日期差 <= 该值才直接采信，否则回退线性扫描找更接近的条目
# - 多个完全匹配择优时，用它判断 date_matched（是否为同一档期的同一条目）
_EXACT_MATCH_DATE_TOLERANCE_DAYS = 180
# 全局日期择优窗口：仅日期差 <= 该值的部分匹配参与择优
_DATE_PREFERENCE_WINDOW_DAYS = 90


@lru_cache(maxsize=_DATE_PARSE_CACHE_SIZE)
def _parse_ymd(date_str: str) -> datetime | None:
    """解析 YYYY-MM-DD，失败返回 None（结果记忆化）"""
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except Exception:
        return None


@lru_cache(maxsize=_DATE_PARSE_CACHE_SIZE)
def _parse_ymd_cached(value: str) -> datetime | None:
    """对完整输入串记忆化后再切片，省掉重复的 isinstance / 切片开销

    ``_parse_ymd`` 只缓存前 10 字符，但每次进入都要先做类型判断与切片；
    全表扫描时同一个日期会被传入数万次，这一步本身就成了可观成本。
    """
    return _parse_ymd(value[:10])


def _coerce_ymd(value: object) -> datetime | None:
    """把任意输入安全转为 datetime；非法输入返回 None（不进缓存）"""
    if not isinstance(value, str) or not value:
        return None
    return _parse_ymd_cached(value)


def date_diff_days(date1: str, date2: str) -> int | None:
    """两个日期相差天数；任一无法解析时返回 **None**。

    与 ``MatchingMixin._date_diff`` 的区别：后者在解析失败时返回 999999 哨兵，
    把「日期缺失」与「日期差极大」压成同一个值 —— 用于择优时可以接受（都算最差），
    但用于**硬校验**会把「条目没有放送日期」误判成「日期差 55 年」而误杀。
    step 层做日期硬校验必须能区分二者，故提供本函数。
    """
    d1 = _coerce_ymd(date1)
    d2 = _coerce_ymd(date2)
    if d1 is None or d2 is None:
        return None
    return abs((d2 - d1).days)


class MatchingMixin:
    """标题匹配与番剧 ID 查找相关方法"""

    # ----- 公开查找入口 -----

    def find_bangumi_id(
        self,
        title: str,
        ori_title: str = None,
        release_date: str = None,
        season: int = 1,
        media_type: str = "",
        candidates_out: list[dict] | None = None,
    ) -> tuple[str, str, bool, dict | None] | None:
        """
        根据标题和其他信息查找 bangumi id

        Args:
            title: 中文标题
            ori_title: 原版标题（通常是日文）
            release_date: 发布日期，格式为 YYYY-MM-DD
            season: 季度，默认为 1（第一季）
            media_type: 请求侧媒体类型（episode/movie/ova/oad/real_action），
                用于在无 release_date 且有多个同标题候选时按类型择优
            candidates_out: 可选出参。传入列表时，会把本次扫描得到的候选
                （与 find_bangumi_candidates 同构）写入其中，使调用方无需
                为取候选再全表扫描一次。仅在真正发生扫描时写入。

        Returns:
            找到匹配的 (bangumi_id, matched_title, date_matched, matched_item) 或 None
            date_matched: 是否通过日期匹配找到的（用于判断季度ID的可信度）
            matched_item: 命中条目本身的 bangumi-data 原始数据（含 title 与
                titleTranslate 全量变体）。季度可信度判定需要它来与下游季节
                过滤器共用同一证据基——仅看选定 matched_title 会漏掉「首变体
                无季号、但另一变体声明了目标季」的情况（issue #280）。
        """
        logger.debug(
            f"正在查找番剧 ID: {title=}, {ori_title=}, {release_date=}, {season=}, {media_type=}"
        )

        # 如果是非第一季，尝试从标题中识别第一季的标题
        original_title = title
        if season > 1:
            # 移除标题中可能包含的季度信息（模式单源 season_suffix）
            title_without_season = strip_season_markers(title, SCOPE_BANGUMI_DATA)

            if title_without_season != title:
                logger.debug(f"移除季度信息后的标题: {title_without_season}")
                title = title_without_season

        # 使用优化的匹配算法，避免重复计算
        result = self._find_bangumi_id_optimized(
            title,
            ori_title,
            release_date,
            original_title,
            season,
            media_type,
            candidates_out,
        )
        if result:
            return result
        return None

    # ----- 精确索引匹配 -----

    def _try_exact_match(
        self,
        title: str,
        ori_title: str,
        release_date: str,
        media_type: str = "",
        season: int = 1,
        evidence_title: str | None = None,
    ) -> tuple[str, str, bool, dict] | None:
        """尝试通过标题索引进行精确匹配（O(1)查找，避免线性扫描）

        :param season: 请求的季度。>1 时同一标题键下可能同时挂着本季与**上一季**
            的条目（别名重叠），需要按条目自身声明的季号筛掉异季候选。
            详见 ``_filter_candidates_by_season``。
        :param evidence_title: 调用方**原始**标题（未被季标剥离改写过）。季号
            收敛后的兜底要靠它判断「请求是否自己声明了这一季」—— ``title``
            此时可能已经是 ``XX Season 2`` 剥完的 ``XX``（见 ``find_bangumi_id``）。

        Returns:
            匹配结果或 None（None 表示需要回退到线性扫描）
        """
        exact_candidates = []
        lookup_keys = [k for k in (title, ori_title) if k]
        for key in lookup_keys:
            items = self._title_index.get(key)
            if items:
                for item in items:
                    bangumi_id = self._extract_bangumi_id(item)
                    if bangumi_id:
                        exact_candidates.append((item, bangumi_id, key))

        if exact_candidates:
            matched_key = exact_candidates[0][2]
            logger.debug(
                f"标题索引命中: key='{matched_key}', 候选数={len(exact_candidates)}"
            )
            # 季号筛选（issue #269）：同名键下可能混着别的季，先按季收敛，
            # 避免「S2 的请求 + S1 的日期恰好落在窗口内」把上一季当成目标季。
            indexed_candidates = exact_candidates
            exact_candidates = self._filter_candidates_by_season(
                exact_candidates, season
            )
            if not exact_candidates:
                # 续作条目不存在时落回日期吻合的基础条目（详见
                # ``_fallback_to_base_entry``）。放在索引路径而不是只放线性
                # 扫描里，是为了让 matched_title / date_matched 与旧行为一致。
                #
                # 但索引路径有一个它自己看不见的盲区：``season > 1`` 时
                # ``find_bangumi_id`` 会**先把季标剥掉**再进来（``XX Season 2``
                # → ``XX``），于是索引只查得到基础条目。「这个索引键下没有本季」
                # 并不等于「库里没有本季」：真实续作往往挂在另一个别名下
                # （``XX 2nd Season``），只有线性扫描的 ``_pick_season_from_partial``
                # 看得见。因此季标被改写过就不在此兜底，交回线性扫描 —— 否则
                # 一条「单季番被加了后缀」的兜底会吃掉真实存在的续作。
                evidence = evidence_title or title
                if evidence == title:
                    exact_candidates = self._fallback_to_base_entry(
                        evidence, indexed_candidates, release_date, season
                    )
            if not exact_candidates:
                return None
            if release_date:
                min_diff = float("inf")
                best = None
                for item, bangumi_id, matched_key in exact_candidates:
                    item_date = item.get("begin", "")
                    if not item_date:
                        continue
                    # 统一走 _date_diff：**候选 begin 与请求日期的比较只有这一个
                    # 实现**。此处曾经直接写 abs((d1 - d2).days)（自带一份解析），
                    # 与线性扫描路径的 _date_diff 构成两套逻辑。后果不是重复代码
                    # 而是口径分叉：任何日期语义的调整只落在 _date_diff 里（例如
                    # 按集号把 begin 外推到预期播出日），这条 O(1) 索引路径就会
                    # 静默绕过 —— 同一个候选在两条路径上算出不同的天数（实测同一
                    # 条目：索引路径 400 天、扫描路径 288 天），是否被采信取决于
                    # 请求恰好走进了哪条路径，这种差异事后极难归因。
                    # 解析代价不是问题：_coerce_ymd 走 _parse_ymd_cached，重复
                    # 解析同一个 release_date 是缓存命中。
                    diff = self._date_diff(item_date, release_date)
                    if diff < min_diff:
                        min_diff = diff
                        best = (bangumi_id, matched_key, True, item)
                if best:
                    if min_diff <= _EXACT_MATCH_DATE_TOLERANCE_DAYS:
                        return best
                    # 日期差超过容差，fall through 到线性扫描检查部分匹配
                    logger.debug(
                        f"标题索引命中但日期差 {min_diff} 天 > "
                        f"{_EXACT_MATCH_DATE_TOLERANCE_DAYS}，回退线性扫描检查部分匹配"
                    )
            else:
                # 原名精确优先：请求**原文标题**与某候选的原文标题逐字相同时，
                # 这个证据比「候选别名里含 OVA / 剧场版 等类型词」的旁证更硬。
                # L1-S4-039：请求 Candy☆Boy（无日期），95419 原名逐字相等，但
                # 中文别名是「Candy☆Boy OVA」，media_type 择优据此把它判成 OVA，
                # 改选了别名相同的 2829。媒体库给的原名与条目原名一致就应当优先。
                #
                # 只认 ori_title，不认 title：title 常是**中文名**，它命中候选的
                # 原文标题只说明「这个名字被当成原名登记了」，不足以推翻类型识别
                # （完美世界 请求会命中第一季条目，而用户要看的是剧场版）。
                # 多个原名精确候选时仍然交给 media_type 择优（同名不同版本）。
                if ori_title:
                    primary = [
                        c
                        for c in exact_candidates
                        if (c[0].get("title") or "") == ori_title
                    ]
                    if primary:
                        exact_candidates = primary

                # 无日期时：若提供了 media_type 且有多个候选，
                # 按 detect_media_type(候选标题) 与请求 media_type 一致性择优
                if media_type and len(exact_candidates) > 1:
                    best = self._select_candidate_by_media_type(
                        exact_candidates, media_type
                    )
                    if best:
                        item, bangumi_id, matched_key = best
                        return (bangumi_id, matched_key, False, item)
                # 无 media_type 或择优未命中（候选均不匹配该类型），回退首个
                first = exact_candidates[0]
                return (first[1], first[2], False, first[0])

        return None

    @staticmethod
    def _candidate_season_numbers(item: dict) -> set[int]:
        """候选条目自身声明的季号集合（原文 + 各语言译名）。

        bangumi-data 的 ``title`` 与 ``titleTranslate`` 都会带季号后缀，
        如 ``正反対な君と僕(第2期)`` / ``相反的你和我 第二季``。
        用 :func:`extract_season_candidates` 而非 ``extract_explicit_season``：
        前者能看到**全部**季号，避免脏标题里互相矛盾的季号被单一返回值掩盖。

        返回空集合表示「标题未声明任何季号」—— 对多季番而言这**通常就是第一季**
        （第一季条目标题不带后缀，续作才带 ``第2期`` / ``第二季``）。调用方
        ``_filter_candidates_by_season`` 会据此把无季号候选按第 1 季处理。
        """
        texts = [item.get("title") or ""]
        translate = item.get("titleTranslate")
        if isinstance(translate, dict):
            for names in translate.values():
                if isinstance(names, list):
                    texts.extend(n for n in names if isinstance(n, str))
                elif isinstance(names, str):
                    texts.append(names)
        found: set[int] = set()
        for text in texts:
            found |= extract_season_candidates(text)
        return found

    def _filter_candidates_by_season(self, candidates: list, season: int) -> list:
        """按请求季号收敛候选（issue #269）。

        背景：标题索引按**别名**建键，而同一部番各季的别名并不共享同一条目。
        ``正相反的你与我`` 只挂在第一季 525565 上（第二季 638497 的别名是
        ``正相反的你与我 第二季``）。于是 S2 的请求只拿到 S1 一条候选，
        日期校验又用 ``|2026-07-04 − 2026-01-11| = 174 ≤ 180`` 放行，
        S2 的请求被解析成 S1 的条目，最终标记到 S1 的那一集上。

        收敛规则（仅在 season > 1 时生效，绝不改变第一季的既有行为）：

        1. 有候选**明确声明**了请求季号 → 只保留它们（正例，最可信）。
        2. 否则（候选全部指向别的季，含只有 1 条、且它无季号 = 第 1 季的情形）
           → 返回空列表判定未命中，让调用方回退线性扫描。
        3. 无季号信息的候选按**第 1 季**视之：请求第 N (>1) 季时它们不匹配。

        season == 1 时直接返回原列表：请求方没有可用的季号信息，任何筛选都
        可能误伤（第一季条目常常根本不写季号）。
        """
        if season <= 1 or not candidates:
            return candidates

        declared: list[tuple[object, set[int]]] = []
        for cand in candidates:
            item = cand[0] if isinstance(cand, tuple) else cand
            seasons = self._candidate_season_numbers(item)
            # 无季号 = 未声明续作身份 = 第一季（见 _candidate_season_numbers 文档）
            declared.append((cand, seasons or {1}))

        # 规则 1：明确声明目标季的优先
        matched = [c for c, seasons in declared if season in seasons]
        if matched:
            if len(matched) < len(candidates):
                logger.debug(
                    f"按季号筛选候选: 目标季={season}，"
                    f"{len(candidates)} → {len(matched)} 条（明确声明本季）"
                )
            return matched

        # 规则 2：候选全部指向别的季 —— 判未命中，回退线性扫描。
        #
        # 这里原本还有一条「剔除声明了其它季号的候选」，但它的推导式与规则 1
        # 逐字相同（``season in seasons``），而 ``seasons or {1}`` 保证每个候选
        # 至少声明了第 1 季 —— 规则 1 已经把所有声明本季的候选取走了，走到这里
        # 时该表达式必然为空，那条分支永远不可达（已删）。文档里「剔除异季」
        # 的语义由规则 1 的补集天然实现：留下的就是异季。
        #
        # 扫描会同时找出 S1（精确 score=1.0）与 S2（部分 score≈0.81），
        # 再由 _select_from_exact_matches(..., season) 按季号选中正确条目。
        # 若在此返回原候选，S1 会被当作 S2 直接采信 —— 正是 issue #269。
        logger.debug(
            f"候选均声明了其它季号，判定为未命中以回退线性扫描: "
            f"目标季={season}, 候选季号={[sorted(s) for _, s in declared]}"
        )
        return []

    def find_bangumi_candidates(
        self,
        title: str,
        ori_title: str = None,
        release_date: str = None,
        limit: int = 5,
    ) -> list[dict]:
        """查找标题对应的候选条目列表（用于候选回传到 trace / 候选队列）

        与 find_bangumi_id 不同，此方法不返回单个最佳匹配，而是返回 top-N 候选，
        每个候选含 id / name / name_cn / score / date，便于上层展示与人工选择。

        Args:
            title: 中文标题
            ori_title: 原版标题
            release_date: 发布日期 YYYY-MM-DD
            limit: 最多返回的候选数，默认 5

        Returns:
            [{"id": "123", "name": "...", "name_cn": "...", "score": 0.85}, ...]
            无候选时返回空列表。
        """
        if not title and not ori_title:
            return []

        try:
            exact_matches, partial_matches, _ = self._scan_candidates(
                title or "", ori_title or "", release_date or ""
            )
        except Exception as e:
            logger.warning(f"find_bangumi_candidates 扫描失败: {e}")
            return []

        return self._collect_candidates(exact_matches, partial_matches, limit)

    def _collect_candidates(
        self, exact_matches: list, partial_matches: list, limit: int = 5
    ) -> list[dict]:
        """把 _scan_candidates 的结果转成候选字典列表

        精确匹配优先（score=1.0，按出现顺序），其余按 score 降序填充至 limit。

        **按 bangumi id 去重**：同一 subject 在 bangumi-data 里可能有两条记录
        （原文一条 + 中文名一条，或两条重复登记），它们共享同一个 id。不去重
        时同一条目会占掉多个 top-5 名额 —— 实测 ``Fate/strange Fake`` 返回
        ``['443831', '290', '95225', '3484', '443831']``，5 个位置里有 2 个是
        同一条目。候选列表是候选队列展示与人工确认的输入，重复项既是噪声，
        也会挤掉真正的第五名。

        抽成独立方法供 find_bangumi_candidates 与
        find_bangumi_id(candidates_out=...) 共用：后者在扫描出结果后顺手产出候选，
        避免「先 find_bangumi_id 判无果、再 find_bangumi_candidates 重扫一遍」。
        """
        candidates: list[dict] = []
        seen_ids: set[str] = set()

        def _push(entry_id: str, payload: dict) -> bool:
            """收一条；同 id 已收过则跳过并返回 False"""
            if entry_id in seen_ids:
                return False
            seen_ids.add(entry_id)
            candidates.append(payload)
            return True

        # 精确匹配优先（score=1.0），按出现顺序。这里**不预先切片**：切片按
        # 「未去重」的条数算，被去重掉的位置会白白少收一条。
        for item, bangumi_id, _match_type in exact_matches:
            if not _push(
                str(bangumi_id),
                {
                    "id": str(bangumi_id),
                    "name": item.get("title", ""),
                    "name_cn": self._get_best_matched_title(item),
                    "score": 1.0,
                    "date": item.get("begin", ""),
                    "source": "bangumi_data_exact",
                },
            ):
                continue
            if len(candidates) >= limit:
                return candidates

        # 部分匹配按 score 降序填充。用 sorted 而非 list.sort：本方法的输入可能
        # 仍被调用方（_find_bangumi_id_optimized）继续使用，就地排序会改变其
        # 并列时的遍历次序，进而影响 _select_from_exact_matches 的日期择优。
        # 去重在这里保留**首次出现**，也就是 score 最高的那条记录。
        for item, score, bangumi_id in sorted(
            partial_matches, key=lambda x: x[1], reverse=True
        ):
            if not _push(
                str(bangumi_id),
                {
                    "id": str(bangumi_id),
                    "name": item.get("title", ""),
                    "name_cn": self._get_best_matched_title(item),
                    "score": round(score, 3),
                    "date": item.get("begin", ""),
                    "source": "bangumi_data_partial",
                },
            ):
                continue
            if len(candidates) >= limit:
                break

        return candidates

    def _select_candidate_by_media_type(
        self,
        candidates: list[tuple[dict, str, str]],
        request_media_type: str,
    ) -> tuple[dict, str, str] | None:
        """在多个同标题候选中按媒体类型择优。

        每个候选从 title + titleTranslate.zh-Hans 中收集所有标题，
        调用 detect_media_type 判断其媒体类型，与 request_media_type 一致者胜出。
        若无一致者，返回 None（由调用方回退首个候选）。

        Args:
            candidates: [(item, bangumi_id, matched_key), ...]
            request_media_type: 请求侧媒体类型（episode/movie/ova/oad/real_action）

        Returns:
            最佳候选或 None
        """
        if not request_media_type or not candidates:
            return None

        request_type = (request_media_type or "").strip().lower()

        def detect_item(item: dict) -> str:
            """扫描候选的所有标题（原文 + 中文翻译）判断媒体类型。"""
            all_titles = self._get_zh_hans_titles(item)
            # 把所有标题拼接成单个字符串传入 title，让 detect_media_type 一次性扫描
            # （detect_media_type 的关键词扫描对中英文均生效）
            combined = " ".join(t for t in all_titles if t)
            return detect_media_type(title=combined, ori_title=item.get("title", ""))

        # episode 是默认类型：优先排除标题中明确含剧场版/OVA/OAD/电影/真人版关键词的候选
        if request_type == "episode":
            preferred = []
            for item, bangumi_id, matched_key in candidates:
                if detect_item(item) == "episode":
                    preferred.append((item, bangumi_id, matched_key))
            if preferred:
                if len(preferred) == 1:
                    logger.debug(
                        f"media_type={request_type} 择优命中唯一剧集候选: "
                        f"{preferred[0][0].get('title', '')}"
                    )
                    return preferred[0]
                logger.debug(
                    f"media_type={request_type} 择优后仍有 {len(preferred)} 个剧集候选，"
                    f"取首个: {preferred[0][0].get('title', '')}"
                )
                return preferred[0]
            logger.debug(
                f"media_type={request_type} 但所有候选均非剧集类型，回退首个候选"
            )
            return None

        # 非 episode：优先选 detect 出来与请求类型一致的候选
        for item, bangumi_id, matched_key in candidates:
            if detect_item(item) == request_type:
                logger.debug(
                    f"media_type={request_type} 择优命中: {item.get('title', '')}"
                )
                return (item, bangumi_id, matched_key)
        return None

    # ----- 线性扫描 -----

    def _scan_candidates(
        self,
        title: str,
        ori_title: str,
        release_date: str,
    ) -> tuple[list, list, int]:
        """线性扫描数据，收集精确匹配与部分匹配候选

        Returns:
            (exact_matches, partial_matches, processed_count)
        """
        exact_matches = []
        partial_matches = []
        processed_count = 0

        # 优化：先进行快速预筛选
        for item in self._parse_data():
            processed_count += 1

            # 快速预筛选：默认要求有简中翻译；若提供了 ori_title，仍可对无 zh-Hans 的条目做日文原标题匹配
            missing_zh = (
                "titleTranslate" not in item or "zh-Hans" not in item["titleTranslate"]
            )
            if title and missing_zh:
                ori_ok = ori_title and str(ori_title).strip() and item.get("title")
                if not ori_ok:
                    continue

            # 一次性计算所有相似度，避免重复计算
            match_info = self._calculate_match_info(
                item, title, ori_title, release_date
            )

            if match_info["exact_match"]:
                # 完全匹配
                bangumi_id = self._extract_bangumi_id(item)
                if bangumi_id:
                    exact_matches.append((item, bangumi_id, match_info["match_type"]))

                    # 如果找到完全匹配，可以提前退出（除非需要检查日期）
                    if not release_date or len(exact_matches) >= 3:
                        break
            elif match_info["score"] > 0.4:
                # 部分匹配
                bangumi_id = self._extract_bangumi_id(item)
                if bangumi_id:
                    partial_matches.append((item, match_info["score"], bangumi_id))

                    # 限制部分匹配的数量以提高性能，但指定 release_date 时保留全部候选供日期择优，防止因截断遗漏正确季
                    if not release_date and len(partial_matches) >= 10:
                        break

        return exact_matches, partial_matches, processed_count

    # ----- 选择最佳匹配 -----

    def _select_from_exact_matches(
        self,
        title: str,
        exact_matches: list,
        partial_matches: list,
        release_date: str,
        season: int,
        evidence_title: str | None = None,
    ) -> tuple[str, str, bool, dict | None] | None:
        """从完全匹配结果中选择最佳匹配

        Returns:
            匹配结果或 None
        """
        # 按匹配类型排序，优先使用中文翻译匹配
        exact_matches.sort(key=lambda x: x[2])

        # 季号筛选（issue #269）：扫描出的「完全匹配」只保证**标题**相等，
        # 不代表**季数**相等。别名重叠时（S1 的别名 `正相反的你与我` 同时也是
        # 请求标题），S2 的请求会在这里拿到 S1 并因日期差 174 ≤ 180 被判为
        # date_matched=True —— 于是 S2 被解析成 S1。
        #
        # 先按候选自身声明的季号筛掉异季候选；若筛到一条不剩，说明本季条目
        # 只出现在部分匹配里（S2 的标题带 `第二季`，与请求标题不完全相等），
        # 此时放弃既有的「日期差 ≤180 就直接采信」捷径，改由下方按季号
        # 在 partial_matches 中择优。
        season_exact = self._filter_candidates_by_season(exact_matches, season)
        # 是否走了「落回基础条目」的兜底。兜底命中意味着请求本身就是单季番
        # 被加了季后缀，日期吻合就是它的全部证据 —— 下面必须按 date_matched=True
        # 返回，否则下游 _judge_season_matched_id 会判「命中的不是目标季」，
        # 转而去爬续集链并报「不存在或集数过多」，兜底等于白兜。索引路径一直
        # 是这么返回的，两条路径不能两种口径。
        used_base_fallback = False
        if not season_exact and season > 1:
            picked = self._pick_season_from_partial(
                title, partial_matches, release_date, season
            )
            if picked is not None:
                return picked
            # 兜底：请求标题自带本季季标、但候选里**没有**该季条目时，落回日期
            # 吻合的基础条目。issue #269 修的是「续作条目存在却被忽略」，不是
            # 「续作条目不存在 → 一律漏标」：单季番被媒体库加上「第二季」后缀，
            # 或 bangumi-data 尚未收录续作时，一律判未命中会白丢整季的标注。
            # 日期是这里的证据基础 —— 请求日期必须落在基础条目的放送窗口内，
            # 真正晚一年的续作请求不会通过。
            season_exact = self._fallback_to_base_entry(
                evidence_title or title, exact_matches, release_date, season
            )
            used_base_fallback = bool(season_exact)
        exact_matches = season_exact
        if not exact_matches:
            return None

        if release_date:
            min_exact_diff = float("inf")
            best_exact_match = None

            # 找到日期最近的完全匹配
            for match_item, match_id, match_type in exact_matches:
                if "begin" in match_item:
                    diff = self._date_diff(match_item["begin"], release_date)
                    if diff < min_exact_diff:
                        min_exact_diff = diff
                        best_exact_match = (match_item, match_id, match_type)

            # 当完全匹配的最佳日期相差超过容差时，检查部分匹配列表中是否存在日期更接近的条目
            # 用于处理同名 OVA 或前传导致误判正片的情况
            if min_exact_diff > _EXACT_MATCH_DATE_TOLERANCE_DAYS and partial_matches:
                logger.debug(
                    f"完全匹配的最佳日期误差高达 {min_exact_diff} 天，启动全局日期择优机制"
                )
                # 按日期由近到远排列部分匹配，逐个做安全校验并采纳首个通过者；
                # 日期更近但名称不相关的条目（如同期播出的其他番剧）不阻断后续候选
                dated_candidates = []
                for match_item, score, match_id in partial_matches:
                    if "begin" in match_item:
                        dated_candidates.append(
                            (
                                self._date_diff(match_item["begin"], release_date),
                                match_item,
                                match_id,
                                score,
                            )
                        )
                dated_candidates.sort(key=lambda x: x[0])

                # 仅日期误差在择优窗口内的条目参与日期择优（升序排列，超出即可终止）
                for diff, pm_item, pm_id, pm_score in dated_candidates:
                    if diff > _DATE_PREFERENCE_WINDOW_DAYS:
                        break

                    # 收集该条目的原名和所有中文翻译
                    pm_all_names = [
                        pm_item.get("title", "")
                    ] + self._get_zh_hans_titles(pm_item)

                    # 安全校验：搜索词必须被包含在候选名的其中之一里，模糊匹配相似度 > 0.8，或关键字符一致
                    is_safe_to_override = (
                        pm_score >= 0.8
                        or any(title in name for name in pm_all_names)
                        or any(
                            self._check_key_characters(title, name)
                            for name in pm_all_names
                        )
                    )

                    if is_safe_to_override:
                        matched_title = self._get_best_matched_title(pm_item)
                        logger.debug(
                            f"因完全匹配结果日期差异过大，采纳日期择优番剧: {matched_title} (日期差距 {diff} 天)"
                        )
                        return (pm_id, matched_title, True, pm_item)

                    logger.debug(
                        f"拒绝日期择优: {pm_item.get('title', '')} 虽然日期接近，但名称差异过大"
                    )

            # 处理存在多个完全匹配的情况，返回日期最接近的条目
            if len(exact_matches) > 1 and best_exact_match:
                logger.debug(
                    f"从多个完全匹配中择优: {best_exact_match[0].get('title', '')}, 日期差距: {min_exact_diff}天"
                )
                matched_title = self._get_best_matched_title(best_exact_match[0])
                date_matched = (
                    season > 1 and min_exact_diff <= _EXACT_MATCH_DATE_TOLERANCE_DAYS
                )
                return (
                    best_exact_match[1],
                    matched_title,
                    date_matched,
                    best_exact_match[0],
                )

        # 返回最高优先级的匹配结果
        result_item = exact_matches[0][0]
        zh_hans = result_item.get("titleTranslate", {}).get("zh-Hans", [])
        zh_hans_str = ", ".join(zh_hans) if zh_hans else ""
        logger.debug(
            f"找到匹配的番剧: {result_item.get('title', '')}, 中文翻译: {zh_hans_str}, bangumi_id: {exact_matches[0][1]}, 匹配方式: {exact_matches[0][2]}"
        )
        # 获取匹配到的标题
        matched_title = self._get_best_matched_title(result_item)
        # 没有通过日期筛选，标记为非日期匹配（兜底命中除外，见上方注释）
        return (exact_matches[0][1], matched_title, used_base_fallback, result_item)

    def _pick_season_from_partial(
        self,
        title: str,
        partial_matches: list,
        release_date: str | None,
        season: int,
    ):
        """从部分匹配里挑出**明确声明了目标季号**的条目（issue #269）。

        用于「完全匹配指向的是别的季」这一情形：S2 的标题带 ``第二季`` / ``(第2期)``
        后缀，与请求标题 ``正相反的你与我`` 并不完全相等，因此只出现在部分匹配里
        （score ≈ 0.81）。此时按季号把它挑出来，比沿用一个标题相同但季数错误的
        完全匹配更可信。

        **光有季号声明不够**：部分匹配的门槛只有 0.4，「XX 第二季」这类查询几乎
        能捞到全库所有带「第二季」的条目（``マジカノ 第二季`` → ``棒球大联盟
        第二季``）。因此要求双重证据：

        1. 名字对得上 —— 去掉季标后与查询同源（相等/包含），或模糊分 ≥ 0.8；
        2. 日期对得上 —— 请求日期落在候选放送日 ±180 天内（没给日期时跳过）。

        只有季号、没有这两条的候选一律不采信，交给基础条目兜底。

        Returns:
            ``(bangumi_id, matched_title, date_matched)``，无合适候选时 None。
        """
        base_query = strip_season_markers(title or "", SCOPE_BANGUMI_DATA).strip()
        for match_item, score, match_id in partial_matches:
            if season not in self._candidate_season_numbers(match_item):
                continue
            if not self._partial_supports_title(match_item, base_query, score):
                logger.debug(
                    f"跳过季号相符但名称无关的候选: {match_item.get('title', '')}"
                )
                continue
            if release_date:
                diff = self._date_diff(match_item.get("begin", ""), release_date)
                if diff > _EXACT_MATCH_DATE_TOLERANCE_DAYS:
                    logger.debug(
                        f"跳过季号相符但日期不符的候选: "
                        f"{match_item.get('title', '')}（日期差 {diff} 天）"
                    )
                    continue
            matched_title = self._get_best_matched_title(match_item)
            logger.debug(
                f"完全匹配指向其它季，改按季号从部分匹配中采纳: "
                f"{matched_title} (目标季={season})"
            )
            return (match_id, matched_title, True, match_item)
        return None

    def _partial_supports_title(
        self, item: dict, base_query: str, score: float
    ) -> bool:
        """部分匹配候选是否与查询同源（去掉季标后相等/包含，或模糊分够高）。

        ``base_query`` 已剥掉季标：``マジカノ 第二季`` → ``マジカノ``。候选侧同样
        剥掉季标再比，否则「同一条目的第二季」永远比不上「同名的第一季别名」。
        """
        if score >= 0.8:
            return True
        if not base_query:
            return False
        names = [item.get("title", "")] + self._get_zh_hans_titles(item)
        for name in names:
            if not name:
                continue
            base = strip_season_markers(name, SCOPE_BANGUMI_DATA).strip()
            if base and (
                base_query == base or base_query in base or base in base_query
            ):
                return True
        return False

    def _fallback_to_base_entry(
        self,
        evidence_title: str,
        exact_matches: list,
        release_date: str | None,
        season: int,
    ) -> list:
        """没有本季条目时，挑出日期吻合的基础条目（issue #269 之后的兜底）。

        触发条件（三条同时满足，缺一不可 —— 这是「宁可漏标」的边界）：

        1. 请求标题**自己**声明了目标季号（``XX 第二季`` / ``XX Season 2``）：
           媒体库明确说这是续作，不是随便一个 S2 请求；
        2. 候选里没有任何条目声明该季（调用方已筛空，这里是既成事实）；
        3. 恰好有完全匹配条目的放送日在请求日期 ±180 天内 —— 日期吻合说明
           请求指的就是这条基础条目（单季番被加了季后缀），而不是还没收录的续作。

        任一条不满足就返回空列表（判未命中）。``正相反的你与我`` 这类**不带**
        季标的 S3 请求因此仍不会退回第一季（见 issue #269 的
        ``test_nonexistent_season_does_not_fall_back_to_season_one``）。

        :param evidence_title: 调用方原始标题（未剥季标）。不能用剥过的 title：
            ``XX Season 2`` 在 ``find_bangumi_id`` 里已被剥成 ``XX``，季标证据
            会凭空消失。
        """
        if not release_date or not exact_matches:
            return []
        if extract_explicit_season(evidence_title) != season:
            return []

        best = None
        best_diff = _EXACT_MATCH_DATE_TOLERANCE_DAYS
        for candidate in exact_matches:
            item = candidate[0]
            diff = self._date_diff(item.get("begin", ""), release_date)
            if diff <= best_diff:
                best, best_diff = candidate, diff

        if best is None:
            logger.debug(
                f"请求声明第 {season} 季但无该季条目，且基础条目日期不吻合，判未命中"
            )
            return []
        logger.debug(
            f"第 {season} 季请求无对应条目，落回日期吻合的基础条目: "
            f"{best[0].get('title', '')}（日期差 {best_diff} 天）"
        )
        return [best]

    def _select_from_partial_matches(
        self,
        partial_matches: list,
    ) -> tuple[str, str, bool, dict | None] | None:
        """从部分匹配结果中选择最佳匹配（模糊匹配）

        Returns:
            匹配结果或 None
        """
        logger.debug("没有找到完全匹配的番剧，尝试进行模糊匹配...")

        # 按匹配度排序
        partial_matches.sort(key=lambda x: x[1], reverse=True)

        if self.verbose_logging:
            logger.debug(f"找到 {len(partial_matches)} 个可能的匹配项:")
            for i, (item, score, _) in enumerate(partial_matches[:5]):
                zh_hans = item.get("titleTranslate", {}).get("zh-Hans", [])
                zh_hans_str = ", ".join(zh_hans) if zh_hans else ""
                logger.debug(
                    f"  {i + 1}. {item.get('title', '')}, 中文翻译: {zh_hans_str}, 匹配度: {score}"
                )

        if partial_matches[0][1] >= DEFAULT_MATCH_CONFIDENCE_THRESHOLD:
            best_match = partial_matches[0][0]
            highest_score = partial_matches[0][1]
            bangumi_id = partial_matches[0][2]
            zh_hans = best_match.get("titleTranslate", {}).get("zh-Hans", [])
            zh_hans_str = ", ".join(zh_hans) if zh_hans else ""
            logger.debug(
                f"找到最佳匹配的番剧: {best_match.get('title', '')}, 中文翻译: {zh_hans_str}, bangumi_id: {bangumi_id}, 匹配度: {highest_score}"
            )
            # 获取匹配到的标题
            matched_title = self._get_best_matched_title(best_match)
            # 模糊匹配标记为非日期匹配
            return (bangumi_id, matched_title, False, best_match)

        return None

    # ----- 优化查找主流程 -----

    def _find_bangumi_id_optimized(
        self,
        title: str,
        ori_title: str = None,
        release_date: str = None,
        original_title: str = None,
        season: int = 1,
        media_type: str = "",
        candidates_out: list[dict] | None = None,
    ) -> tuple[str, str, bool, dict | None] | None:
        """优化的番剧ID查找算法，避免重复计算相似度

        candidates_out 见 find_bangumi_id 同名参数：以**最后一次**扫描的结果
        覆盖写入，保证与未命中时单独调用 find_bangumi_candidates(original_title)
        等价（递归用原始标题重试时，写入的即原始标题的候选）。

        Returns:
            Optional[tuple[str, str, bool, dict | None]]:
                (bangumi_id, matched_title, date_matched, matched_item) 或 None
            date_matched: 是否通过日期匹配找到的（用于判断季度ID的可信度）
            matched_item: 命中条目原始数据，供季度可信度判定与下游季节过滤器
                共用同一证据基（见 find_bangumi_id 同名字段）。
        """
        # 首先尝试精确匹配索引（O(1)查找，避免线性扫描）
        # 兜底要看「调用方原话」，不能用被季标剥离改写过的 title（见 _try_exact_match）
        evidence_title = original_title or title
        result = self._try_exact_match(
            title, ori_title, release_date, media_type, season, evidence_title
        )
        if result:
            return result

        # 精确索引未命中，回退到线性扫描模糊匹配
        logger.debug("开始尝试完全匹配...")
        exact_matches, partial_matches, processed_count = self._scan_candidates(
            title, ori_title, release_date
        )

        # 顺手产出候选：BangumiDataStep 在未命中时用它回传 trace，
        # 省掉一次完全相同的全表扫描（未命中路径原本要扫两遍）。
        if candidates_out is not None:
            try:
                candidates_out[:] = self._collect_candidates(
                    exact_matches, partial_matches
                )
            except Exception as e:
                logger.debug(f"bangumi-data 候选回传失败（不影响主流程）: {e}")

        if self.verbose_logging:
            logger.debug(
                f"处理了 {processed_count} 个项目，找到 {len(exact_matches)} 个完全匹配，{len(partial_matches)} 个部分匹配"
            )

        # 处理完全匹配
        if exact_matches:
            return self._select_from_exact_matches(
                title,
                exact_matches,
                partial_matches,
                release_date,
                season,
                evidence_title,
            )

        # 处理部分匹配
        if partial_matches:
            result = self._select_from_partial_matches(partial_matches)
            if result:
                return result

        # 如果处理过标题，再用原始标题尝试一次
        if original_title and original_title != title:
            logger.debug(f"使用原始标题 {original_title} 再次尝试匹配")
            return self._find_bangumi_id_optimized(
                original_title,
                ori_title,
                release_date,
                None,
                season,
                media_type,
                candidates_out,
            )

        logger.debug("未找到匹配的番剧 ID")
        return None

    # ----- 标题匹配辅助 -----

    def _match_title_fuzzy(self, item: dict, title: str, ori_title: str = None) -> bool:
        """检查番剧条目是否可能匹配给定的标题（模糊匹配）"""
        if not item or "title" not in item:
            return False

        # 检查中文标题包含关系或高度相似
        if title:
            # 首先检查中文翻译
            if "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
                for zh_title in item["titleTranslate"]["zh-Hans"]:
                    # 检查包含关系
                    if title in zh_title or zh_title in title:
                        return True
                    # 检查高度相似（相似度>0.7）
                    similarity = fuzz.ratio(zh_title, title) / 100.0
                    if similarity > 0.7:
                        return True

        # 检查原始标题包含关系
        if ori_title and "title" in item:
            if ori_title in item["title"] or item["title"] in ori_title:
                return True

        # 用中文标题检查原始标题包含关系
        if title and "title" in item:
            if title in item["title"] or item["title"] in title:
                return True

        return False

    def _match_title(self, item: dict, title: str, ori_title: str = None) -> str | None:
        """
        检查番剧条目是否匹配给定的标题

        返回:
            匹配的类型，用于排序优先级，None表示不匹配
            'zh-hans': 中文翻译匹配（优先级最高）
            'title': 原始标题匹配
        """
        if not item or "title" not in item:
            return None

        # 1. 首先检查中文翻译匹配 (优先级最高)
        if title and "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
            if title in item["titleTranslate"]["zh-Hans"]:
                return "zh-hans"

        # 2. 检查原始标题匹配
        if ori_title and item["title"] == ori_title:
            return "title"
        elif title and item["title"] == title:  # 用中文标题也匹配原始标题字段
            return "title"

        return None

    def _get_zh_hans_titles(self, item: dict) -> list[str]:
        """获取条目的所有中文标题"""
        titles = []

        # 添加原始标题（如果存在）
        if "title" in item:
            titles.append(item["title"])

        # 添加中文翻译标题
        if "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
            titles.extend(item["titleTranslate"]["zh-Hans"])

        return titles

    def _get_best_matched_title(self, item: dict) -> str:
        """获取最佳匹配的标题（优先返回中文标题）"""
        # 优先返回中文翻译标题
        if "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
            zh_titles = item["titleTranslate"]["zh-Hans"]
            if zh_titles:
                return zh_titles[0]  # 返回第一个中文标题

        # 如果没有中文标题，返回原始标题
        return item.get("title", "")

    def _is_date_close(self, date1: str, date2: str, max_days: int = 60) -> bool:
        """检查两个日期是否在允许的范围内"""
        try:
            diff = self._date_diff(date1, date2)
            return diff <= max_days
        except Exception:
            return True  # 如果日期解析失败，默认认为日期匹配

    def _check_key_characters(self, title1: str, title2: str) -> bool:
        """检查两个标题的关键字符是否匹配"""
        if not title1 or not title2:
            return False

        # 提取关键字符（去除常见的无意义字符）
        def extract_key_chars(text: str) -> str:
            # 去除空格、标点符号等
            text = re.sub(r"[^\u4e00-\u9fff\w]", "", text)
            return text.lower()

        key1 = extract_key_chars(title1)
        key2 = extract_key_chars(title2)

        # 如果关键字符完全相同，返回True
        if key1 == key2:
            return True

        # 检查关键字符的相似度
        if len(key1) > 3 and len(key2) > 3:
            similarity = fuzz.ratio(key1, key2) / 100.0
            return similarity > 0.9  # 90%相似度认为匹配

        return False

    def _date_diff(self, date1: str, date2: str) -> int:
        """计算两个日期之间的天数差；解析失败时返回 999999 哨兵

        实现统一委托 ``date_diff_days``，避免两套解析逻辑各自演化。
        哨兵把「日期缺失」与「日期差极大」压成同一个值，用于候选择优
        可以接受（两者都算最差）；但**日期硬校验**必须直接用
        ``date_diff_days`` 并显式区分 None，否则会把「条目没有放送日期」
        误判成「日期差 55 年」而误杀（参见 #4）。
        """
        diff = date_diff_days(date1, date2)
        if diff is None:
            logger.debug(f"日期解析失败，按不匹配处理: {date1!r} / {date2!r}")
            return 999999  # 返回一个非常大的数字表示不匹配
        return diff

    def _calculate_match_info(
        self, item: dict, title: str, ori_title: str = None, release_date: str = None
    ) -> dict:
        """一次性计算所有匹配信息，避免重复计算"""
        # 空白原标题按缺失处理，避免其作为有效字符串参与包含判定
        if ori_title is not None and not str(ori_title).strip():
            ori_title = None
        result = {
            "exact_match": False,
            "match_type": None,
            "score": 0.0,
            "best_zh_score": 0.0,
            "best_zh_title": "",
        }

        # 检查中文翻译匹配
        if title and "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
            for zh_title in item["titleTranslate"]["zh-Hans"]:
                # 检查完全相等
                if title == zh_title:
                    result["exact_match"] = True
                    result["match_type"] = "zh-hans"
                    result["score"] = 1.0
                    return result

                # 计算相似度
                similarity = fuzz.ratio(zh_title, title) / 100.0
                if similarity > result["best_zh_score"]:
                    result["best_zh_score"] = similarity
                    result["best_zh_title"] = zh_title

                # 检查高度相似（相似度>0.9）
                if similarity > 0.9:
                    result["exact_match"] = True
                    result["match_type"] = "zh-hans"
                    result["score"] = similarity
                    return result

        # 检查原始标题匹配
        if ori_title and "title" in item:
            if ori_title == item["title"]:
                result["exact_match"] = True
                result["match_type"] = "title"
                result["score"] = 1.0
                return result

        if title and "title" in item and not ori_title:
            if title == item["title"]:
                result["exact_match"] = True
                result["match_type"] = "title"
                result["score"] = 1.0
                return result

        # 如果没有完全匹配，计算模糊匹配分数
        score = 0.0

        # 中文翻译匹配得分
        if result["best_zh_score"] > 0:
            # 检查是否包含关系
            if (
                title
                and "titleTranslate" in item
                and "zh-Hans" in item["titleTranslate"]
            ):
                for zh_title in item["titleTranslate"]["zh-Hans"]:
                    if title in zh_title or zh_title in title:
                        score += 0.15
                        break

            # 检查高度相似的中文标题（相似度>0.8）
            if result["best_zh_score"] > 0.8:
                score += 0.2

            # 检查关键字符匹配
            if self._check_key_characters(title, result["best_zh_title"]):
                score += 0.1

            # 中文翻译匹配权重60%
            score += result["best_zh_score"] * 0.6

        # 原标题匹配得分
        if ori_title and "title" in item:
            similarity = fuzz.ratio(item["title"], ori_title) / 100.0
            score += similarity * 0.3

            if ori_title in item["title"] or item["title"] in ori_title:
                score += 0.1

        # 用中文标题匹配原始标题
        if title and "title" in item and not ori_title:
            similarity = fuzz.ratio(item["title"], title) / 100.0
            score += similarity * 0.2

            if title in item["title"] or item["title"] in title:
                score += 0.1

        # 发布日期匹配得分
        if release_date and "begin" in item:
            if self._is_date_close(item["begin"], release_date, 30):
                score += 0.15
            elif self._is_date_close(item["begin"], release_date, 120):
                score += 0.05

        result["score"] = min(score, 1.0)
        return result

    def _calculate_match_score(
        self, item: dict, title: str, ori_title: str = None, release_date: str = None
    ) -> float:
        """计算条目与给定信息的匹配得分（保持向后兼容）"""
        match_info = self._calculate_match_info(item, title, ori_title, release_date)
        return match_info["score"]

    def _extract_bangumi_id(self, item: dict) -> str | None:
        """从番剧条目中提取 bangumi id"""
        if not item or "sites" not in item:
            return None

        for site in item.get("sites", []):
            if site.get("site") == "bangumi":
                site_id = site.get("id")
                if site_id:
                    return site_id

        return None

    # ----- 调试用搜索 -----

    def search_title(self, title: str) -> list[dict]:
        """
        搜索指定标题的所有可能匹配项，用于调试

        Args:
            title: 搜索的标题

        Returns:
            匹配的条目列表
        """
        results = []

        for item in self._parse_data():
            # 检查标题或标题的一部分是否匹配
            jp_title = item.get("title", "")
            zh_hans_titles = []

            if "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
                zh_hans_titles = item["titleTranslate"]["zh-Hans"]

            match_found = False
            # 检查原始标题
            if title.lower() in jp_title.lower() or jp_title.lower() in title.lower():
                match_found = True

            # 检查中文翻译
            if not match_found:
                for zh_title in zh_hans_titles:
                    if (
                        title.lower() in zh_title.lower()
                        or zh_title.lower() in title.lower()
                    ):
                        match_found = True
                        break

            if match_found:
                bangumi_id = self._extract_bangumi_id(item)
                if bangumi_id:
                    results.append(
                        {
                            "title": jp_title,
                            "zh_hans": zh_hans_titles,
                            "begin": item.get("begin", ""),
                            "bangumi_id": bangumi_id,
                        }
                    )

        return results
