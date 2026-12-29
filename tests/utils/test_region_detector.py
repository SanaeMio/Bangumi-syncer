"""制作地区 7 层识别与过滤单元测试（含 eval/fixtures 138 条回归）。"""

from __future__ import annotations

import glob
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.utils.region_detector import (
    VALID_REGIONS,
    detect_subject_regions,
    evaluate_region_filter,
    format_allowed_regions,
    format_region_names,
    parse_allowed_regions,
    project_subject_for_region,
)


class TestRegionParsingAndFormatting:
    def test_empty_and_all_five_normalize_to_empty(self):
        assert parse_allowed_regions("") == []
        assert parse_allowed_regions(None) == []
        assert parse_allowed_regions([]) == []
        assert parse_allowed_regions(list(VALID_REGIONS)) == []
        assert parse_allowed_regions("jp,cn,western,kr,other") == []

    def test_dedup_order_and_chinese_comma(self):
        assert parse_allowed_regions("kr，jp,invalid,JP,cn") == ["jp", "cn", "kr"]
        assert format_allowed_regions(["western", "jp", "jp"]) == "jp,western"
        assert format_allowed_regions(VALID_REGIONS) == ""
        assert format_region_names({"kr", "jp"}) == "日本、韩国"


class TestLayeredRegionDetection:
    def test_layer0_manual_override_beats_meta_tags(self):
        subj = {"id": 1, "meta_tags": ["日本"], "name": "テスト"}
        res = detect_subject_regions(subj, manual_override="cn")
        assert res.source == "manual_override"
        assert res.regions == frozenset({"cn"})

    def test_layer1_meta_tags_and_platform(self):
        res = detect_subject_regions({"meta_tags": ["中国", "美国"], "platform": "TV"})
        assert res.source == "meta_tags"
        assert res.regions == frozenset({"cn", "western"})

        plat_res = detect_subject_regions({"platform": "华语剧"})
        assert plat_res.source == "meta_tags"
        assert plat_res.regions == frozenset({"cn"})

    def test_layer2_infobox_list_and_wiki_precheck(self):
        subj_list = {
            "infobox": [
                {"key": "中文名", "value": "测试"},
                {"key": "国家/地区", "value": "日本 / 法国"},
            ]
        }
        res = detect_subject_regions(subj_list)
        assert res.source == "infobox_country"
        assert res.regions == frozenset({"jp", "western"})

        # 无国家/地区/语言/产地/线索关键词时预检短路，不触发 parse_infobox
        with patch("app.utils.region_detector.parse_infobox") as mock_parse:
            res_skip = detect_subject_regions(
                {
                    "name": "Mystery",
                    "infobox": "{{Infobox animanga/TVAnime\n|中文名=谜\n}}",
                }
            )
            mock_parse.assert_not_called()
            assert res_skip.source == "unknown"

        subj_wiki = {"infobox": "{{Infobox animanga/TVAnime\n|国家/地区=中国大陆\n}}"}
        res_wiki = detect_subject_regions(subj_wiki)
        assert res_wiki.source == "infobox_country"
        assert res_wiki.regions == frozenset({"cn"})

    def test_layer3_source_country_and_language(self):
        res_c = detect_subject_regions({}, source_country="US", source_language="ja")
        assert res_c.source == "source_country"
        assert res_c.regions == frozenset({"western"})

        res_l = detect_subject_regions({}, source_language="zh-Hans")
        assert res_l.source == "source_language"
        assert res_l.regions == frozenset({"cn"})

    def test_layer4_strong_scripts_and_latin_not_western(self):
        assert detect_subject_regions(
            {"name": "ぼっち・ざ・ろっく！"}
        ).regions == frozenset({"jp"})
        assert detect_subject_regions(
            {"name": "나 혼자만 레벨업"}
        ).regions == frozenset({"kr"})
        assert detect_subject_regions({"name": "AKIRA"}).source == "unknown"

        res_bd = detect_subject_regions({"name": "AKIRA"}, bangumi_data_lang="ja")
        assert res_bd.source == "bangumi_data_lang"
        assert res_bd.regions == frozenset({"jp"})

    def test_layer5_tags_top20_exact_only_and_infobox_clues(self):
        # 含子串但不等于白名单项时不应误命中
        res_no = detect_subject_regions(
            {"tags": [{"name": "日本电影节"}], "name": "Test"}
        )
        assert res_no.source == "unknown"

        # 超过前 20 项的 tag 不应触发
        tags = [{"name": f"tag{i}"} for i in range(20)] + [{"name": "美国"}]
        assert (
            detect_subject_regions({"tags": tags, "name": "Test"}).source == "unknown"
        )

        # infobox 制作线索命中
        res_clue = detect_subject_regions(
            {
                "name": "Test Show",
                "infobox": [{"key": "播放平台", "value": "哔哩哔哩"}],
            }
        )
        assert res_clue.source == "infobox_clues"
        assert res_clue.regions == frozenset({"cn"})

        # ABC Animation / ABCアニメーション / NBCUniversal 不得误判为欧美
        for hint_val in ("ABC Animation", "ABCアニメーション", "NBCUniversal"):
            res_jp = detect_subject_regions(
                {
                    "name": "Mystery Title",
                    "infobox": [{"key": "制作", "value": hint_val}],
                }
            )
            assert res_jp.regions == frozenset({"jp"}), hint_val
            assert res_jp.source == "infobox_clues"

        # CBS/Sony 等不含欧美强特征的条目不得误标为 western（落入 unknown Fail-Open）
        res_cbs = detect_subject_regions(
            {
                "name": "Mystery Title",
                "infobox": [{"key": "制作", "value": "CBS/Sony"}],
            }
        )
        assert "western" not in res_cbs.regions
        assert res_cbs.source == "unknown"

        res_west = detect_subject_regions(
            {
                "name": "Mystery Title",
                "infobox": [{"key": "播放平台", "value": "Adult Swim"}],
            }
        )
        assert res_west.regions == frozenset({"western"})
        assert res_west.source == "infobox_clues"

    @pytest.mark.parametrize(
        "jp_title",
        [
            "機動戦士Ζガンダム",
            "龍が如く",
            "進撃の巨人",
            "鬼滅の刃",
            "銀河英雄伝説",
            "薔薇乙女",
        ],
    )
    def test_layer6_jp_titles_not_misclassified_as_cn(self, jp_title: str):
        # 去掉假名后只检验纯汉字部分也不应误判为简体中文
        kanji_only = "".join(ch for ch in jp_title if "\u4e00" <= ch <= "\u9fff")
        res = detect_subject_regions({"name": kanji_only})
        assert "cn" not in res.regions

    @pytest.mark.parametrize(
        "cn_title",
        ["凡人修仙传", "斗破苍穹", "罗小黑战记", "灵笼", "镇魂街", "时光代理人"],
    )
    def test_layer6_simplified_cn_hanzi_detected(self, cn_title: str):
        res = detect_subject_regions({"name": cn_title})
        assert res.source == "name_simplified_hanzi"
        assert res.regions == frozenset({"cn"})


class TestFilterEvaluationAndProjection:
    def test_coproduction_intersection_and_fail_open_and_exempt(self):
        co_prod = detect_subject_regions({"meta_tags": ["日本", "美国"]})
        assert evaluate_region_filter(["jp"], co_prod).allowed is True
        assert evaluate_region_filter(["cn"], co_prod).allowed is False

        unknown = detect_subject_regions({"name": "Unknown Title"})
        assert evaluate_region_filter(["jp"], unknown).allowed is True

        cn_only = detect_subject_regions({"meta_tags": ["中国"]})
        exempt = evaluate_region_filter(["jp"], cn_only, custom_mapping_exempt=True)
        assert exempt.allowed is True
        assert exempt.exempted is True

    def test_project_subject_for_region_keeps_minimal_fields(self):
        full = {
            "id": 123,
            "type": 2,
            "platform": "TV",
            "name": "テスト",
            "name_cn": "测试",
            "summary": "很长的简介" * 50,
            "images": {"large": "https://example.com/a.jpg"},
            "meta_tags": ["日本"],
            "tags": [{"name": f"t{i}", "count": i} for i in range(30)],
        }
        projected = project_subject_for_region(full)
        assert projected["id"] == 123
        assert projected["meta_tags"] == ["日本"]
        assert "summary" not in projected
        assert "images" not in projected
        assert len(projected["tags"]) == 20

    def test_project_subject_for_region_skips_wiki_parse_when_l1_resolved(self):
        full = {
            "id": 456,
            "type": 2,
            "platform": "TV",
            "meta_tags": ["日本"],
            "infobox": "{{Infobox animanga/TVAnime\n|国家/地区=日本\n|动画制作=测试\n}}",
        }
        with patch("app.utils.region_detector.parse_infobox") as mock_parse:
            projected = project_subject_for_region(full)
        mock_parse.assert_not_called()
        assert "infobox" not in projected
        assert projected["meta_tags"] == ["日本"]


class TestEvalFixturesRegression:
    def test_all_eval_fixture_subjects_high_coverage(self):
        root = Path(__file__).resolve().parents[2]
        subjects: dict[str, dict] = {}

        def walk(obj):
            if isinstance(obj, dict):
                sid = str(obj.get("id") or obj.get("subject_id") or "")
                if sid.isdigit() and (
                    "meta_tags" in obj
                    or "tags" in obj
                    or "infobox" in obj
                    or "platform" in obj
                ):
                    subjects[sid] = obj
                for val in obj.values():
                    walk(val)
            elif isinstance(obj, list):
                for val in obj:
                    walk(val)
            elif isinstance(obj, str) and obj.lstrip().startswith(("{", "[")):
                try:
                    walk(json.loads(obj))
                except Exception:
                    pass

        for path in sorted(glob.glob(str(root / "eval/fixtures/*.json"))):
            with open(path, encoding="utf-8") as fh:
                walk(json.load(fh))

        assert len(subjects) >= 130
        detected_count = 0
        unknown_ids: list[str] = []
        for sid, subj in subjects.items():
            res = detect_subject_regions(subj)
            if res.regions:
                detected_count += 1
            else:
                unknown_ids.append(sid)

        # 允许极少数无任何地区证据的条目落入 unknown（Fail-Open 放行）
        assert detected_count / len(subjects) >= 0.98, f"unknown={unknown_ids}"
