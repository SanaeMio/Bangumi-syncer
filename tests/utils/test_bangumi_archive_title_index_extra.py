"""ArchiveTitleIndex 多策略标题匹配分支测试（mock 底层查找，不建真实 FTS）。"""

from __future__ import annotations

from app.plugins.builtin.bangumi_archive.archive import _title_index as ti


class _FakeIndex(ti.ArchiveTitleIndex):
    def __init__(self, title_map=None, fuzzy_map=None):
        self.title_map = title_map or {}
        self.fuzzy_map = fuzzy_map or {}
        self.title_calls: list[tuple[str, object]] = []
        self.fuzzy_calls: list[str] = []

    def find_subject_ids_by_title(self, title, year=None):
        self.title_calls.append((title, year))
        return list(self.title_map.get(title, []))

    def find_subject_ids_fuzzy(self, title):
        self.fuzzy_calls.append(title)
        return list(self.fuzzy_map.get(title, []))


def _setup(
    monkeypatch,
    title_map,
    fuzzy_map,
    strip_map=None,
    segments=None,
    prefixes=("P ",),
):
    strip_map = strip_map or {}
    monkeypatch.setattr(
        ti, "_strip_season_episode_suffix", lambda t: strip_map.get(t, t)
    )
    monkeypatch.setattr(ti, "_split_title_segments", lambda t: list(segments or [t]))
    monkeypatch.setattr(ti, "_MEDIA_PREFIX_VARIANTS", tuple(prefixes))
    return _FakeIndex(title_map, fuzzy_map)


class TestFindQueryTitleBranches:
    def test_no_suffix_exact_hit_returns_exact(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"标题": [1, 2]},
            {},
            segments=["标题"],  # 单段，不触发主段匹配
        )
        ids, exact = idx.find_subject_ids_for_query_title("标题", year=2020)
        assert (ids, exact) == ([1, 2], True)
        assert idx.title_calls[0] == ("标题", 2020)

    def test_suffix_main_segment_priority_with_dedup(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"Q2": [9], "Q": [1, 2], "Q主": [3, 1]},
            {},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副标题"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Q2")
        assert (ids, exact) == ([3, 1, 2], True)

    def test_suffix_stripped_ids_plus_original_ids(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"Q2": [1, 9], "Q": [1, 2], "Q主": []},
            {},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Q2")
        assert (ids, exact) == ([1, 9, 2], True)

    def test_suffix_only_stripped_ids(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"Q2": [], "Q": [1, 2], "Q主": []},
            {},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Q2")
        assert (ids, exact) == ([1, 2], True)

    def test_suffix_stripped_empty_main_and_original(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"Q2": [9], "Q": [], "Q主": [3, 9]},
            {},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Q2")
        assert (ids, exact) == ([3, 9], True)

    def test_no_suffix_main_match_with_media_prefix_variants(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"LongTitle": [10], "MainTitle": [20], "P LongTitle": [30]},
            {},
            segments=["MainTitle", "副标题"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("LongTitle")
        assert (ids, exact) == ([30, 10], True)

    def test_no_suffix_main_match_without_variant_returns_original(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"LongTitle": [10], "MainTitle": [20]},
            {},
            segments=["MainTitle", "副标题"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("LongTitle")
        assert (ids, exact) == ([10], True)

    def test_no_suffix_main_match_when_ids_empty(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {"MainTitle": [20]},
            {},
            segments=["MainTitle", "副标题"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("LongTitle")
        assert (ids, exact) == ([20], True)

    def test_no_suffix_fuzzy_fallback(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {},
            {"Unknown": [(7, 0.9), (8, 0.4)]},
            segments=["Unknown"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Unknown")
        assert (ids, exact) == ([7, 8], False)
        assert idx.fuzzy_calls == ["Unknown"]

    def test_suffix_fuzzy_stripped_then_original_fallback(self, monkeypatch):
        idx = _setup(
            monkeypatch,
            {},
            {"Q": [(5, 0.8)]},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副"],
        )
        ids, exact = idx.find_subject_ids_for_query_title("Q2")
        assert (ids, exact) == ([5], False)

        idx2 = _setup(
            monkeypatch,
            {},
            {"Q2": [(6, 0.7)]},
            strip_map={"Q2": "Q"},
            segments=["Q主", "副"],
        )
        ids2, exact2 = idx2.find_subject_ids_for_query_title("Q2")
        assert (ids2, exact2) == ([6], False)
        assert idx2.fuzzy_calls == ["Q", "Q2"]

    def test_original_exact_hit_when_main_segment_absent(self, monkeypatch):
        # 无后缀剥离、多段但主段短于 4 不触发；原始 ids 兜底
        idx = _setup(
            monkeypatch,
            {"abcd:xyz": [42]},
            {},
            segments=["abc", "xyz"],  # 主段 <4 → _try_main_segment_match 返回 []
        )
        ids, exact = idx.find_subject_ids_for_query_title("abcd:xyz")
        assert (ids, exact) == ([42], True)


class TestTryMainSegmentMatch:
    def test_fewer_than_two_segments_or_short(self, monkeypatch):
        idx = _FakeIndex({"x": [1]})
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: ["single"])
        assert idx._try_main_segment_match("single", "single") == []
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: [])
        assert idx._try_main_segment_match("single", "single") == []

    def test_suffix_stripped_requires_main_longer(self, monkeypatch):
        idx = _FakeIndex({"ab": [1], "abcd": [2]})
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: ["ab", "sub"])
        assert idx._try_main_segment_match("title", "abcd") == []
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: ["abcd", "sub"])
        assert idx._try_main_segment_match("title", "ab", year=5) == [2]
        assert idx.title_calls[-1] == ("abcd", 5)

    def test_no_suffix_requires_main_len_4(self, monkeypatch):
        idx = _FakeIndex({"abc": [1], "abcd": [2]})
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: ["abc", "sub"])
        assert idx._try_main_segment_match("title", "title") == []
        monkeypatch.setattr(ti, "_split_title_segments", lambda t: ["abcd", "sub"])
        assert idx._try_main_segment_match("title", "title") == [2]

    def test_main_segment_match_returns_lookup_result(self, monkeypatch):
        idx = _FakeIndex({"主标题测": [7]})
        monkeypatch.setattr(
            ti, "_split_title_segments", lambda t: ["主标题测", "副标题"]
        )
        assert idx._try_main_segment_match("x", "x", year=2021) == [7]
        assert idx.title_calls[-1] == ("主标题测", 2021)
