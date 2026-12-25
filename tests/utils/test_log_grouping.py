"""
日志分组解析测试
"""

from app.utils.log_grouping import group_log_lines


def _line(run_id: str, level: str, message: str) -> str:
    return f"[2026/07/16 09:00:01.123] [{level}] [run:{run_id}] {message}"


class TestGroupLogLines:
    def test_group_by_run_id_interleaved(self):
        lines = [
            _line("sync_a", "INFO", "同步开始: 番剧A S01E01 (plex)"),
            _line("sync_b", "INFO", "同步开始: 番剧B S01E02 (emby)"),
            _line("sync_a", "INFO", "bgm: 番剧A 已标记为看过"),
            _line("sync_b", "INFO", "bgm: 番剧B 已标记为看过"),
            _line("sync_a", "INFO", "同步结束: status=success"),
            _line("sync_b", "INFO", "同步结束: status=success"),
        ]
        result = group_log_lines(lines)
        assert len(result["groups"]) == 2
        run_ids = {g["run_id"] for g in result["groups"]}
        assert run_ids == {"sync_a", "sync_b"}
        for g in result["groups"]:
            assert g["status"] == "success"
            assert g["line_count"] == 3

    def test_login_orphan_not_grouped(self):
        lines = [
            _line("sync_a", "INFO", "同步开始: 番剧A S01E01 (plex)"),
            "[2026/07/16 09:00:02.000] [INFO] 用户 admin 登录成功，IP: 127.0.0.1",
            _line("sync_a", "INFO", "同步结束: status=success"),
        ]
        result = group_log_lines(lines)
        assert len(result["groups"]) == 1
        assert result["groups"][0]["run_id"] == "sync_a"
        assert len(result["orphans"]) == 1
        assert "登录成功" in result["orphans"][0]

    def test_module_tag_preserved_in_group(self):
        lines = [
            _line("sync_1", "INFO", "同步开始: 番剧A S01E01 (plex)"),
            _line("sync_1", "INFO", "[mod:匹配] Bangumi API 请求成功"),
        ]
        result = group_log_lines(lines)
        assert "[mod:匹配]" in result["groups"][0]["lines"][1]

    def test_heuristic_ambiguous_on_overlap(self):
        lines = [
            "[2026/07/16 09:00:01.000] [INFO] 接收到同步请求：番剧A",
            "[2026/07/16 09:00:02.000] [INFO] 接收到同步请求：番剧B",
            "[2026/07/16 09:00:03.000] [INFO] bgm: 番剧A 已标记为看过",
            "[2026/07/16 09:00:04.000] [INFO] bgm: 番剧B 已标记为看过",
        ]
        result = group_log_lines(lines)
        assert len(result["groups"]) >= 1
        assert any(g.get("ambiguous") for g in result["groups"])

    def test_level_counts(self):
        lines = [
            _line("sync_1", "INFO", "同步开始: 番剧A S01E01 (plex)"),
            _line("sync_1", "DEBUG", "detail"),
            _line("sync_1", "INFO", "bgm: 番剧A 已标记为看过"),
            _line("sync_1", "ERROR", "fail"),
        ]
        result = group_log_lines(lines)
        counts = result["groups"][0]["level_counts"]
        assert counts.get("DEBUG") == 1
        assert counts.get("INFO") == 2
        assert counts.get("ERROR") == 1

    def test_truncated_flag(self):
        lines = [_line("sync_1", "INFO", "同步开始: 番剧A S01E01 (plex)")]
        result = group_log_lines(lines, truncated_run_ids={"sync_1"})
        assert result["groups"][0]["truncated"] is True

    def test_title_from_sync_start_line(self):
        lines = [
            _line(
                "retry_1",
                "INFO",
                "同步开始: 关于同组的染谷同学是性感女优这件事。 S01E01 (retry-plex)",
            ),
            _line("retry_1", "ERROR", "bgm: 未查询到番剧信息，跳过"),
            _line("retry_1", "INFO", "同步结束: status=error"),
        ]
        group = group_log_lines(lines)["groups"][0]
        assert "染谷" in group["title"]
        assert group["season"] == 1
        assert group["episode"] == 1
        assert group["source"] == "retry-plex"

    def test_duration_ms(self):
        lines = [
            "[2026/07/16 09:50:37.165] [INFO] [run:retry_1] 同步开始: 番剧A S01E01 (plex)",
            "[2026/07/16 09:50:39.135] [INFO] [run:retry_1] 同步结束: status=error",
        ]
        group = group_log_lines(lines)["groups"][0]
        assert group["duration_ms"] == 1970

    def test_duration_ms_without_millis(self):
        """毫秒可选：无毫秒日志也要能算出时长（不能静默变 None）"""
        lines = [
            "[2026/07/16 09:50:37] [INFO] [run:retry_2] 同步开始: 番剧A S01E01 (plex)",
            "[2026/07/16 09:50:39] [INFO] [run:retry_2] 同步结束: status=error",
        ]
        group = group_log_lines(lines)["groups"][0]
        assert group["duration_ms"] == 2000

    def test_duration_ms_with_long_fraction(self):
        """小数秒超过 6 位（%f 只吃 1~6 位）：截断后照常算时长，不能静默丢

        TIMESTAMP_RE 放行 ``\\.\\d+``，但 strptime 的 %f 只接受 1~6 位。
        不截断的话整行解析失败 —— 分组还在，duration_ms 却是 None，最难发现。
        """
        lines = [
            "[2026/07/16 09:50:37.1234567] [INFO] [run:retry_3] 同步开始: 番剧A S01E01 (plex)",
            "[2026/07/16 09:50:39.1234567] [INFO] [run:retry_3] 同步结束: status=error",
        ]
        group = group_log_lines(lines)["groups"][0]
        assert group["duration_ms"] == 2000

    def test_unrecognized_group_goes_to_orphans(self):
        lines = [_line("sync_test_1", "INFO", "hello sync")]
        result = group_log_lines(lines)
        assert result["groups"] == []
        assert len(result["orphans"]) == 1


def _tagged_line(run_id: str, req_id: str, batch_id: str, message: str) -> str:
    tags = f" [run:{run_id}]"
    if req_id:
        tags += f" [req:{req_id}]"
    if batch_id:
        tags += f" [batch:{batch_id}]"
    return f"[2026/07/16 09:00:01.123] [INFO]{tags} {message}"


class TestGroupTagExtraction:
    def test_extracts_req_and_batch_tags(self):
        lines = [
            _tagged_line(
                "sync_a", "req_abc", "batch_1_100", "同步开始: 番剧A S01E01 (plex)"
            ),
            _tagged_line(
                "sync_a", "req_abc", "batch_1_100", "同步结束: status=success"
            ),
        ]
        group = group_log_lines(lines)["groups"][0]
        assert group["req_id"] == "req_abc"
        assert group["batch_id"] == "batch_1_100"

    def test_empty_tags_when_absent(self):
        lines = [
            "[2026/07/16 09:00:01.000] [INFO] [run:sync_a] 同步开始: 番剧A S01E01 (plex)",
        ]
        group = group_log_lines(lines)["groups"][0]
        assert group["req_id"] == ""
        assert group["batch_id"] == ""

    def test_mixed_run_level_grouping_unchanged(self):
        lines = [
            _tagged_line("sync_a", "req", "", "同步开始: 番剧A S01E01 (plex)"),
            _tagged_line("sync_b", "", "batch", "同步开始: 番剧B S01E02 (emby)"),
        ]
        result = group_log_lines(lines)
        assert {g["run_id"] for g in result["groups"]} == {"sync_a", "sync_b"}
        by_run = {g["run_id"]: g for g in result["groups"]}
        assert by_run["sync_a"]["req_id"] == "req"
        assert by_run["sync_b"]["batch_id"] == "batch"


class TestParseLogHeader:
    def test_parses_optional_chinese_module_tag(self):
        from app.utils.log_grouping import parse_log_header

        header = parse_log_header(
            "[2026/07/16 09:00:01.123] [INFO] [mod:同步编排] "
            "[run:sync_a] [req:r1] [batch:b1] 同步开始"
        )
        assert header == {
            "timestamp": "2026/07/16 09:00:01.123",
            "level": "INFO",
            "component": "同步编排",
        }

    def test_legacy_line_without_module_tag_still_parses(self):
        from app.utils.log_grouping import parse_log_header

        header = parse_log_header(
            "[2026/07/16 09:00:01.000] [WARN] [run:sync_a] 旧日志消息"
        )
        assert header == {
            "timestamp": "2026/07/16 09:00:01.000",
            "level": "WARNING",
            "component": None,
        }

    def test_level_must_come_from_header_not_message(self):
        from app.utils.log_grouping import parse_log_header

        header = parse_log_header(
            "[2026/07/16 09:00:01.000] [INFO] [mod:匹配] 正文提到 ERROR 不算错误级别"
        )
        assert header["level"] == "INFO"
        assert parse_log_header("没有时间戳但正文 ERROR")["level"] is None
