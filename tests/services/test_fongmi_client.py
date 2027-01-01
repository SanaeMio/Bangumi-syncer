"""fongmi client 集数解析与完成判定"""

import pytest

from app.plugins.builtin.fongmi.client import (
    media_is_complete,
    media_to_record,
    parse_episode_info,
)
from app.plugins.builtin.fongmi.models import FongmiDevice

_LONG_MIN = -9223372036854775808


def _device() -> FongmiDevice:
    return FongmiDevice(
        ip="192.168.1.100",
        port=9978,
        uuid="abcd1234",
        name="客厅电视",
        device_type=1,
    )


# ===== parse_episode_info =====


@pytest.mark.parametrize(
    "url,artist,expect_season,expect_ep",
    [
        # 1. SxxExx 系列
        # 方案 B：S01 视为默认（无季号），返回 season=1
        ("http://x/S01E001.mp4", "", 1, 1),
        ("http://x/S01E003.mp4", "", 1, 3),
        ("http://x/s1e1.mp4", "", 1, 1),
        ("http://x/S01.E05.mkv", "", 1, 5),
        # S>1 才视为多季
        ("http://x/S02E12.mp4", "", 2, 12),
        ("http://x/show S02E03 [1080p].mkv", "", 2, 3),
        ("http://x/S03E05.mkv", "", 3, 5),
        # 2. EP/Exx 系列（含分隔符变体）
        ("http://x/EP05.mp4", "", 1, 5),
        ("http://x/ep12.mp4", "", 1, 12),
        ("http://x/E03.mp4", "", 1, 3),
        ("http://x/E.05.mp4", "", 1, 5),
        ("http://x/E-12.mp4", "", 1, 12),
        ("http://x/EP_03.mp4", "", 1, 3),
        # 3. 中文集号（集/话/話/章/期/回）
        ("http://x/第3集.mp4", "", 1, 3),
        ("http://x/第10话.mp4", "", 1, 10),
        ("http://x/第5話.mp4", "", 1, 5),
        ("http://x/第5章.mp4", "", 1, 5),
        ("http://x/第8回.mp4", "", 1, 8),
        # 「第2期」视为季号标记（season=2），季号被移除后无集号数字，回退为 1
        ("http://x/第2期.mp4", "", 2, 1),
        # 4. #番号格式
        ("http://x/Show #01.mp4", "", 1, 1),
        ("http://x/番剧 #12.mkv", "", 1, 12),
        # 5. 方括号/书名号内纯数字
        ("http://x/[01].mp4", "", 1, 1),
        ("http://x/番剧【12】.mkv", "", 1, 12),
        ("http://x/Show(05).mp4", "", 1, 5),
        # 6. 用户真实样本：凡人修仙传（夸父盘统一标为 S01，应视为 season=1）
        (
            "http://127.0.0.1:6678/proxy/play/夸父盘/凡人修仙传/F.S01E003.mp4",
            "[1013.46MB] 001-4K F.S01E003.mp4",
            1,
            3,
        ),
        # 斗破苍穹年番 207 集（url 含端口 6678 不应干扰）
        (
            "http://127.0.0.1:6678/proxy/play/夸父盘/斗破苍穹年番/207 4K.mp4",
            "[909.50MB] 201-300 207 4K.mp4",
            1,
            207,
        ),
        ("http://x/夸父盘/斗破苍穹年番/207 4K.mp4", "", 1, 207),
        ("", "[909.50MB] 201-300 207 4K.mp4", 1, 207),
        # 7. 纯数字文件名
        ("http://x/01.mp4", "", 1, 1),
        ("http://x/12.mp4", "", 1, 12),
        # 8. 带分辨率标记
        ("http://x/05 1080p.mp4", "", 1, 5),
        ("http://x/12.720p.mkv", "", 1, 12),
        # 9. 方括号内为文件大小，应跳过
        ("", "[1.63GB] 001-4K.mp4", 1, 1),
        ("", "[734MB] 01-100 04 4K.mp4", 1, 4),
        # 10. 带端口号的 url 不应误解析端口为集号
        ("http://127.0.0.1:9978/proxy/斗破苍穹年番/207.mp4", "", 1, 207),
        # 11. 明确季号标记（方案 B：仅这些情况返回 season>1）
        ("http://x/番剧 第二季/EP05.mp4", "", 2, 5),
        ("http://x/番剧 第二期/第3集.mp4", "", 2, 3),
        ("http://x/番剧 第3季/05.mp4", "", 3, 5),
        ("http://x/Show Season 2/EP05.mp4", "", 2, 5),
        ("http://x/Show Season 02/E03.mp4", "", 2, 3),
        # 12. 无信息回退
        ("", "", 1, 1),
    ],
)
def test_parse_episode_info(url, artist, expect_season, expect_ep):
    season, ep = parse_episode_info(url, artist)
    assert season == expect_season
    assert ep == expect_ep


def test_parse_episode_info_url_priority_over_artist():
    """url 中的 S01E001 应优先于 artist 中的数字"""
    season, ep = parse_episode_info("http://x/S02E05.mp4", "[1GB] 999-4K.mp4")
    assert season == 2
    assert ep == 5


# ===== media_is_complete =====


def test_media_is_complete_above_threshold():
    media = {"title": "测试番", "duration": 100000, "position": 96000}
    assert media_is_complete(media, 95) is True


def test_media_is_complete_below_threshold():
    media = {"title": "测试番", "duration": 100000, "position": 50000}
    assert media_is_complete(media, 95) is False


def test_media_is_complete_no_title():
    media = {"duration": 100000, "position": 96000}
    assert media_is_complete(media, 95) is False


def test_media_is_complete_live_stream_long_min():
    """直播流 duration 为 Long.MIN_VALUE，不视为完成"""
    media = {
        "title": "直播",
        "duration": _LONG_MIN,
        "position": 1000,
    }
    assert media_is_complete(media, 95) is False


def test_media_is_complete_negative_duration():
    media = {"title": "x", "duration": -1, "position": 100}
    assert media_is_complete(media, 95) is False


def test_media_is_complete_zero_position():
    media = {"title": "x", "duration": 100000, "position": 0}
    assert media_is_complete(media, 95) is False


# ===== media_to_record =====


def test_media_to_record_basic():
    media = {
        "title": "凡人修仙传",
        "url": "http://x/夸父盘/凡人修仙传/F.S01E001.mp4",
        "artist": "[1.63GB] 001-4K F.S01E001.mp4",
        "duration": 1400000,
        "position": 1380000,
    }
    rec = media_to_record(_device(), media)
    assert rec is not None
    assert rec.title == "凡人修仙传"
    assert rec.season == 1
    assert rec.episode == 1
    assert rec.device_ip == "192.168.1.100"
    assert rec.device_name == "客厅电视"


def test_media_to_record_no_title_returns_none():
    media = {"url": "http://x", "duration": 100, "position": 99}
    assert media_to_record(_device(), media) is None


def test_media_to_record_empty_title_returns_none():
    media = {"title": "  ", "url": "http://x", "duration": 100, "position": 99}
    assert media_to_record(_device(), media) is None


# ===== 剧场版/电影识别 =====


@pytest.mark.parametrize(
    "url,artist,expect_movie,why",
    [
        # 有季集结构 → 剧集（最强信号，优先于关键词）
        ("http://x/S01E05.mp4", "", False, "SxxExx 季集结构"),
        ("http://x/番剧/第3集.mp4", "", False, "第N集结构"),
        ("http://x/普通番剧/EP05.mkv", "", False, "EPxx 结构"),
        ("http://x/[05].mp4", "", False, "方括号集号"),
        # 合集/范围 → 剧集
        ("http://x/Show.EP01-12.1080p.mkv", "", False, "EP01-12 范围"),
        ("http://x/某番剧 全集.mkv", "", False, "全集标记"),
        # 电影关键词（无季集结构时生效）→ movie
        ("http://x/剧场版/君の名は.mp4", "", True, "剧场版关键词"),
        ("http://x/劇場版/鬼滅の刃.mp4", "", True, "劇場版关键词"),
        ("http://x/电影/流浪地球.mkv", "", True, "电影关键词"),
        ("http://x/My Movie.mp4", "", True, "Movie 关键词"),
        # artist 也参与判定
        ("http://x/video.mp4", "[2GB] 剧场版 4K.mp4", True, "artist 含关键词"),
        # 无季集结构 + 带年份 → movie（单片命名习惯）
        ("http://x/Spirited.Away.2001.1080p.mkv", "", True, "年份单片"),
        ("http://x/君の名は.2016.BluRay.mkv", "", True, "年份单片"),
        # 有季集结构时，年份不足以判 movie
        ("http://x/Show.2021.S02E05.mkv", "", False, "季集结构优先于年份"),
        # 普通剧集（无结构无关键词）→ 保守判 episode
        ("http://x/12.mp4", "", False, "无信号 → 保守 episode"),
        ("", "", False, "空输入 → 保守 episode"),
    ],
)
def test_detect_media_type_from_media(url, artist, expect_movie, why):
    """fongmi 媒体类型：**文件名结构**优先于关键词（2026-09 重写）

    fongmi 是唯一没有类型字段的源（播放器只推 title/url/artist），
    故必须从文件名推断。旧实现只做关键词扫描（``_is_movie``），
    准确率低；现改为结构化信号优先。
    """
    from app.plugins.builtin.fongmi.client import detect_media_type_from_media

    got = detect_media_type_from_media(url, artist or None)
    assert got == ("movie" if expect_movie else "episode"), why


def test_media_to_record_movie_sets_is_movie():
    """剧场版记录：is_movie=True, season=1, episode=1"""
    media = {
        "title": "你的名字",
        "url": "http://x/夸父盘/你的名字.剧场版.mp4",
        "artist": "[2.5GB] 君の名は 剧场版 4K.mp4",
        "duration": 6000000,
        "position": 5800000,
    }
    rec = media_to_record(_device(), media)
    assert rec is not None
    assert rec.is_movie is True
    assert rec.season == 1
    assert rec.episode == 1


def test_media_to_record_episode_not_movie():
    """普通剧集记录：is_movie=False, 集号正常解析"""
    media = {
        "title": "凡人修仙传",
        "url": "http://x/夸父盘/凡人修仙传/F.S01E003.mp4",
        "artist": "[1.63GB] 001-4K F.S01E003.mp4",
        "duration": 1400000,
        "position": 1380000,
    }
    rec = media_to_record(_device(), media)
    assert rec is not None
    assert rec.is_movie is False
    assert rec.season == 1
    assert rec.episode == 3


def test_media_to_debug_dict_includes_is_movie():
    """调试输出应包含 is_movie 字段"""
    from app.plugins.builtin.fongmi.client import media_to_debug_dict

    media = {
        "title": "鬼灭之刃 剧场版",
        "url": "http://x/剧场版/鬼灭之刃.mkv",
        "artist": "",
        "duration": 100000,
        "position": 99000,
    }
    d = media_to_debug_dict(_device(), media)
    assert d["media"]["is_movie"] is True
    assert d["media"]["parsed_season"] == 1
    assert d["media"]["parsed_episode"] == 1


def test_detect_media_type_duration_signals():
    """时长证据：≥70 分钟判 movie、<70 分钟证伪年份推断、未知时退回命名习惯"""
    from app.plugins.builtin.fongmi.client import (
        _MOVIE_MIN_DURATION_MS,
        detect_media_type_from_media,
    )

    M = 60 * 1000  # 一分钟的毫秒数

    # 无季集结构 + 长时长 → movie（新信号：无任何命名线索的电影文件）
    assert detect_media_type_from_media("http://x/君の名は.mp4", "", 106 * M) == "movie"
    # 70 分钟边界：恰好达标 / 差一毫秒
    assert (
        detect_media_type_from_media(
            "http://x/zhengpian.mkv", "", _MOVIE_MIN_DURATION_MS
        )
        == "movie"
    )
    assert (
        detect_media_type_from_media(
            "http://x/zhengpian.mkv", "", _MOVIE_MIN_DURATION_MS - 1
        )
        == "episode"
    )
    # 短时长证伪「带年份=电影」：带年份的 OVA/SP 是旧规则主要误判源
    assert (
        detect_media_type_from_media("http://x/OVA.2016.mkv", "", 24 * M) == "episode"
    )
    # 时长未知（未传 / None）→ 年份规则保持原行为（向后兼容）
    assert detect_media_type_from_media("http://x/OVA.2016.mkv", "") == "movie"
    assert detect_media_type_from_media("http://x/OVA.2016.mkv", "", None) == "movie"
    # 非法 duration（bool / 0 / 负数 / 直播 LONG_MIN / 非数值）一律视为未知
    from app.plugins.builtin.fongmi.client import _LONG_MIN

    for bad in (True, 0, -1, _LONG_MIN, "7200000"):
        assert (
            detect_media_type_from_media("http://x/OVA.2016.mkv", "", bad) == "movie"
        ), bad
    # 季集结构仍是最强信号：长时长抢不走
    assert (
        detect_media_type_from_media("http://x/Show.S01E05.mkv", "", 120 * M)
        == "episode"
    )
    # 电影关键词仍优先于短时长（关键词是显式意图）
    assert (
        detect_media_type_from_media("http://x/剧场版/短篇.mp4", "", 20 * M) == "movie"
    )


def test_media_to_record_long_duration_movie():
    """无命名信号的 106 分钟文件凭时长判 movie：is_movie=True, season=1, episode=1"""
    media = {
        "title": "某电影",
        "url": "http://x/media/君の名は.1080p.mkv",
        "duration": 6360000,  # 106 分钟
        "position": 1000,
    }
    rec = media_to_record(_device(), media)
    assert rec is not None
    assert rec.is_movie is True
    assert rec.media_type == "movie"
    assert (rec.season, rec.episode) == (1, 1)


def test_media_to_record_short_duration_ov_with_year_stays_episode():
    """带年份但只有 24 分钟的文件：时长证伪年份推断，判 episode"""
    media = {
        "title": "某 OVA",
        "url": "http://x/media/某作品.OVA.2016.1080p.mkv",
        "duration": 1440000,  # 24 分钟
        "position": 500,
    }
    rec = media_to_record(_device(), media)
    assert rec is not None
    assert rec.is_movie is False
    assert rec.media_type == "episode"
