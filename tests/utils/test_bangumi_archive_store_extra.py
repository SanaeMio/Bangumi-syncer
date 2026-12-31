"""ArchiveStore 查询与字段适配的补充测试（合成 SQLite，不读真实库）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.plugins.builtin.bangumi_archive.archive import _store as store_mod
from app.plugins.builtin.bangumi_archive.archive._store import ArchiveStore


def _build_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE subject (
            id INTEGER PRIMARY KEY, type INTEGER, name TEXT, name_cn TEXT,
            infobox TEXT, platform TEXT, summary TEXT, nsfw INTEGER, date TEXT,
            favorite TEXT, series INTEGER, tags TEXT, score TEXT,
            score_details TEXT, rank INTEGER, meta_tags TEXT
        );
        CREATE TABLE episode (
            id INTEGER PRIMARY KEY, name TEXT, name_cn TEXT, description TEXT,
            airdate TEXT, disc INTEGER, duration INTEGER, subject_id INTEGER,
            sort INTEGER, type INTEGER
        );
        CREATE TABLE subject_relation (
            subject_id INTEGER, relation_type INTEGER,
            related_subject_id INTEGER, "order" INTEGER
        );
        """
    )
    subjects = [
        (
            1,
            2,
            "番1",
            "中1",
            "{{Infobox|话数=12}}",
            "WEB",
            "sum",
            0,
            "2020-01-01",
            '{"done": 1}',
            1,
            '["a"]',
            '{"x": 1}',
            '{"y": 2}',
            10,
            '[{"k": "v"}]',
        ),
        (
            2,
            6,
            "剧2",
            "剧2cn",
            "{{Infobox|集数=8}}",
            "TV",
            "",
            1,
            "2020-06-01",
            "bad-json",
            0,
            "bad-json",
            "bad-json",
            "bad-json",
            0,
            "bad-json",
        ),
        (3, 2, "无日期", "", "", "", "", 0, "", "", 0, "", "", "", 0, ""),
    ]
    conn.executemany(
        "INSERT INTO subject VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", subjects
    )
    conn.executemany(
        "INSERT INTO episode VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (10, "E1", "第1集", "", "2020-01-02", 0, 1440, 1, 1, 0),
            (11, "E2", "第2集", "", "2020-01-09", 0, 1440, 1, 2, 0),
            (12, "SP", "特别篇", "", "", 1, 600, 1, 3, 1),
        ],
    )
    conn.executemany(
        "INSERT INTO subject_relation VALUES (?,?,?,?)",
        [
            (1, 3, 10, 0),
            (1, 2, 20, 1),
            (1, 1, 50, 2),
            (10, 3, 30, 0),
            (30, 3, 10, 0),  # 环
            (20, 2, 40, 0),
            (1, 99, 99, 3),
        ],
    )
    conn.commit()
    conn.close()


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "archive.db"
    _build_db(db)
    fake_archive = MagicMock()
    fake_archive.get_active_db_path.return_value = db
    with patch.object(store_mod, "bangumi_archive", fake_archive):
        s = ArchiveStore()
        yield s, db
        s.close()


class TestConnection:
    def test_missing_db_returns_none(self, tmp_path):
        fake_archive = MagicMock()
        fake_archive.get_active_db_path.return_value = tmp_path / "missing.db"
        with patch.object(store_mod, "bangumi_archive", fake_archive):
            s = ArchiveStore()
            assert s.get_subject(1) is None
            assert s.get_episodes(1) == []
            assert s.get_related_subjects(1) == []
            assert s.find_related_by_relation(1, 3) == []
            assert s.find_related_by_relations(1, (3,)) == []
            assert s.find_sequel_chain(1) == []
            assert s.find_prequel_chain(1) == []
            assert s.find_series_closure(1) == []
            assert s.find_franchise_closure(1) == []
            assert s.count_rows("subject") == 0
            s.close()

    def test_reconnect_when_active_path_changes(self, store, tmp_path):
        s, db1 = store
        assert s.get_subject(1).get("id") == 1
        old_conn = s._conn

        db2 = tmp_path / "other.db"
        _build_db(db2)
        conn = sqlite3.connect(str(db2))
        conn.execute("DELETE FROM subject WHERE id = 1")
        conn.commit()
        conn.close()
        store_mod.bangumi_archive.get_active_db_path.return_value = db2
        assert s.get_subject(1) is None
        assert s._conn is not old_conn

    def test_corrupt_db_returns_none(self, tmp_path):
        db = tmp_path / "bad.db"
        db.write_bytes(b"not a sqlite database")
        fake_archive = MagicMock()
        fake_archive.get_active_db_path.return_value = db
        with patch.object(store_mod, "bangumi_archive", fake_archive):
            s = ArchiveStore()
            assert s._get_connection() is None
            s.close()


class TestSubjectAndEpisodeQueries:
    def test_get_subject_adapts_json_infobox_and_eps(self, store):
        s, _ = store
        subj = s.get_subject(1)
        assert subj is not None
        assert subj["tags"] == ["a"]
        assert subj["score"] == {"x": 1}
        assert subj["score_details"] == {"y": 2}
        assert subj["meta_tags"] == [{"k": "v"}]
        assert subj["favorite"] == {"done": 1}
        assert subj["eps"] == 12
        assert isinstance(subj["infobox"], list)

        real = s.get_subject(2)
        assert real is not None
        assert real["eps"] == 8
        assert real["favorite"] == "bad-json"  # 非法 JSON 保留原值
        assert real["tags"] == "bad-json"
        assert real["infobox"] == [{"key": "集数", "value": "8"}]

        nodate = s.get_subject(3)
        assert nodate is not None and nodate["infobox"] == []

    def test_get_subject_type_filter_and_missing(self, store):
        s, _ = store
        assert s.get_subject(999) is None
        assert s.get_subject(2, subject_type=2) is None
        assert s.get_subject(2, subject_type=6)["id"] == 2

    def test_get_subject_sql_error_returns_none(self, store):
        s, db = store
        conn = sqlite3.connect(str(db))
        conn.execute("DROP TABLE subject")
        conn.commit()
        conn.close()
        assert s.get_subject(1) is None

    def test_get_episodes_adapts_and_filters(self, store):
        s, _ = store
        all_eps = s.get_episodes(1)
        assert [e["id"] for e in all_eps] == [10, 11, 12]
        normals = s.get_episodes(1, episode_type=0)
        assert [e["id"] for e in normals] == [10, 11]
        assert normals[0].get("ep") == 1 and normals[1].get("ep") == 2
        assert s.get_episodes(999) == []

    def test_get_episodes_sql_error_returns_empty(self, store):
        s, db = store
        conn = sqlite3.connect(str(db))
        conn.execute("DROP TABLE episode")
        conn.commit()
        conn.close()
        assert s.get_episodes(1) == []

    def test_airdate_query_empty_subject_ids_short_circuits(self, store):
        s, _ = store
        assert (
            s.get_episodes_by_airdate("2020-01-01", "2020-12-31", subject_ids=set())
            == []
        )
        rows = s.get_episodes_by_airdate("2020-01-01", "2020-12-31")
        assert len(rows) == 2  # SP 无 airdate 被排除


class TestRelationQueries:
    def test_get_related_subjects_and_filters(self, store):
        s, _ = store
        rels = s.get_related_subjects(1)
        by_id = {r["id"]: r for r in rels}
        assert by_id[10]["type"] == 3
        assert by_id[10]["relation"] != ""
        assert by_id[20]["type"] == 2
        assert by_id[99]["relation"] == "其他"
        assert s.find_related_by_relation(1, 3) == [10]
        assert s.find_related_by_relations(1, (3, 2)) == [10, 20]
        assert s.find_related_by_relations(1, ()) == []

    def test_chains_and_cycles(self, store):
        s, _ = store
        assert s.find_sequel_chain(1, max_hops=10) == [10, 30]
        assert s.find_prequel_chain(1, max_hops=10) == [20, 40]
        assert s.find_sequel_chain(999) == []
        assert s.find_prequel_chain(999) == []

    def test_series_and_franchise_closures(self, store):
        s, _ = store
        closure = s.find_series_closure(1, max_hops=10)
        assert set(closure) == {10, 20, 40, 30}
        assert s.find_series_closure(1, max_hops=0) == []
        franchise = s.find_franchise_closure(1, max_hops=10)
        assert set(franchise) == {10, 20, 40, 30, 50}
        assert s.find_franchise_closure(1, relation_types=(), max_hops=10) == []
        limited = s.find_franchise_closure(1, max_hops=1)
        assert 1 not in limited

    def test_relation_sql_error_returns_empty(self, store):
        s, db = store
        conn = sqlite3.connect(str(db))
        conn.execute("DROP TABLE subject_relation")
        conn.commit()
        conn.close()
        assert s.get_related_subjects(1) == []
        assert s.find_related_by_relation(1, 3) == []
        assert s.find_related_by_relations(1, (3,)) == []
        assert s.find_sequel_chain(1) == []
        assert s.find_prequel_chain(1) == []
        assert s.find_series_closure(1) == []
        assert s.find_franchise_closure(1) == []


class TestCountAndBatchFilter:
    def test_count_rows_valid_and_invalid(self, store):
        s, _ = store
        assert s.count_rows("subject") == 3
        assert s.count_rows("episode") == 3
        assert s.count_rows("no_such_table") == 0

    def test_get_subjects_by_ids_with_filter(self, store):
        s, _ = store
        skip: set[int] = set()
        result = s.get_subjects_by_ids_with_filter(
            [999, 1, 2, 3], {2}, "2020-01-01", "2021-01-01", 10, skip_ids=skip
        )
        assert [r["id"] for r in result] == [1, 3]
        assert skip == {999, 1, 2, 3}

        skipped = {1}
        result2 = s.get_subjects_by_ids_with_filter(
            [1, 3], {2}, "", "", 10, skip_ids=skipped
        )
        assert [r["id"] for r in result2] == [3]
        assert skipped == {1, 3}

        result3 = s.get_subjects_by_ids_with_filter(
            [1, 3], {2}, "", "", 1, skip_ids=set()
        )
        assert [r["id"] for r in result3] == [1]

        # 日期下界/上界过滤（空日期保留）
        assert [
            r["id"]
            for r in s.get_subjects_by_ids_with_filter(
                [1, 2], {2, 6}, "2020-02-01", "2020-03-01", 10
            )
        ] == []
        assert [
            r["id"]
            for r in s.get_subjects_by_ids_with_filter(
                [1, 2], {2, 6}, "2020-01-01", "2020-06-01", 10
            )
        ] == [1]

    def test_max_ids_to_fetch_cap(self, store, monkeypatch):
        s, _ = store
        monkeypatch.setattr(ArchiveStore, "MAX_IDS_TO_FETCH", 2)
        result = s.get_subjects_by_ids_with_filter(
            [1, 2, 3], {2, 6}, "", "", 10, skip_ids=set()
        )
        assert [r["id"] for r in result] == [1, 2]


class TestAdapters:
    def test_infobox_int_field_variants(self):
        assert (
            ArchiveStore._infobox_int_field(
                [{"key": "话数", "value": [{"v": "13"}, {"v": "extra"}]}], "话数"
            )
            == 13
        )
        assert (
            ArchiveStore._infobox_int_field(
                [{"key": "话数", "value": [{"v": "no digit"}]}], "话数"
            )
            == 0
        )
        assert (
            ArchiveStore._infobox_int_field([{"key": "话数", "value": 12}], "话数") == 0
        )
        assert (
            ArchiveStore._infobox_int_field(
                [{"key": "话数", "value": "（未定）"}], "话数"
            )
            == 0
        )
        assert ArchiveStore._infobox_int_field([], "话数") == 0

    def test_adapt_subject_row_infobox_variants(self):
        list_infobox = [{"key": "k", "value": "v"}]
        row = ArchiveStore._adapt_subject_row({"infobox": list_infobox})
        assert row["infobox"] == list_infobox
        row2 = ArchiveStore._adapt_subject_row({"infobox": None})
        assert row2["infobox"] == []
        row3 = ArchiveStore._adapt_subject_row({"infobox": "not wiki"})
        assert row3["infobox"] == []
        row4 = ArchiveStore._adapt_subject_row({"tags": "[]", "favorite": "{bad"})
        assert row4["tags"] == []
        assert row4["favorite"] == "{bad"

    def test_adapt_relation_row_none_type(self):
        out = ArchiveStore._adapt_relation_row(
            {"subject_id": 1, "relation_type": None, "related_subject_id": 2}
        )
        assert out == {"id": 2, "relation": "其他", "type": None, "order": 0}
