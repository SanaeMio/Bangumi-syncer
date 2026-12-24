"""日志分组解析辅助函数与启发式边界补充测试。"""

from __future__ import annotations

from app.utils import log_grouping as lg


def test_extract_level_variants():
    assert lg._extract_level("no level here") is None
    assert lg._extract_level("[2026/01/01 00:00:00] [WARN] x") == "WARNING"
    assert lg._extract_level("[WARNING ] x") == "WARNING"
    assert lg._extract_level("[INFO ] x") == "INFO"


def test_parse_timestamp_dt_invalid_paths():
    assert lg._parse_timestamp_dt("not-a-date") is None
    assert lg._parse_timestamp_dt("bad.123") is None
    assert lg._parse_timestamp_dt("2026/07/16 09:00:01.1234567") is not None


def test_duration_ms_empty_and_invalid():
    assert lg._duration_ms([]) is None
    assert lg._duration_ms(["bad", "2026/07/16 09:00:01.000"]) is None
    assert lg._duration_ms(["2026/07/16 09:00:01.000"]) == 0


def test_parse_title_info_retry_quoted_and_source_variants():
    lines = [
        "重试同步记录 12: 重试标题 S02E05 (plex)",
        "title='更长标题名称'",
        "title='短'",
        "source='quoted-src'",
        "其他 S03E07 内容",
    ]
    info = lg._parse_title_info(lines)
    assert info == {
        "title": "更长标题名称",
        "season": 2,
        "episode": 5,
        "source": "quoted-src",
    }
    # 在重试行基础上来源被括号覆盖；若没有括号则用引号来源
    lines2 = [
        "重试同步记录 1: 标题A S01E02",
        "source='foo' S04E05",
    ]
    info2 = lg._parse_title_info(lines2)
    assert info2["title"] == "标题A"
    assert info2["season"] == 1 and info2["episode"] == 2
    assert info2["source"] == "foo"


def test_looks_like_sync_group_and_infer_status_branches():
    assert lg._looks_like_sync_group(["x"], {"title": "t"}) is True
    assert lg._looks_like_sync_group(["同步开始: x"], {}) is True
    assert lg._looks_like_sync_group(["bgm: x"], {}) is True
    assert lg._looks_like_sync_group(["无关行"], {}) is False

    assert lg._infer_status(["同步结束: status=ignored"]) == "ignored"
    assert lg._infer_status(["bgm: 已标记", "背景 bgm: 跳过"]) == "ignored"
    assert lg._infer_status(["普通行"]) == "unknown"
    assert lg._infer_status(["bgm: 归档"]) == "success"


def test_heuristic_start_and_end_same_line():
    line = "同步开始: 番剧A S01E01 (plex) bgm: 番剧A 已标记为看过"
    result = lg.group_log_lines([line])
    assert len(result["groups"]) == 1
    group = result["groups"][0]
    assert group["run_id"].startswith("heuristic_")
    assert group["title"] == "番剧A"
    assert group["status"] == "ignored" or group["status"] == "success"
    assert result["orphans"] == []


def test_heuristic_unclosed_group_marked_ambiguous():
    result = lg.group_log_lines(
        [
            "",
            "   ",
            "同步开始: 未完成番剧 S01E02 (emby)",
            "普通日志附加行",
        ]
    )
    assert len(result["groups"]) == 1
    group = result["groups"][0]
    assert group["ambiguous"] is True
    assert group["title"] == "未完成番剧"
    assert group["line_count"] == 2


def test_heuristic_non_sync_line_without_open_group_is_orphan():
    result = lg.group_log_lines(["完全无关的日志行"])
    assert result["groups"] == []
    assert result["orphans"] == ["完全无关的日志行"]
