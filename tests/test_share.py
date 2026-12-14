import pytest

from app.baidu.errors import BaiduError
from app.baidu.share import build_files, parse_share_url, strip_prefix


def test_parse_url_variants():
    assert parse_share_url("https://pan.baidu.com/s/1AbCdE?pwd=xy12") == ("1AbCdE", "xy12")
    assert parse_share_url("https://pan.baidu.com/s/1AbCdE", "pw99") == ("1AbCdE", "pw99")
    assert parse_share_url("https://pan.baidu.com/share/init?surl=AbCdE&pwd=1234") == ("1AbCdE", "1234")
    with pytest.raises(BaiduError):
        parse_share_url("https://example.com/s/1abc")
    with pytest.raises(BaiduError):
        parse_share_url("https://pan.baidu.com/apaas/share?surl=abc&pwd=1")


def test_strip_virtual_root():
    assert strip_prefix("/sharelink123-456/stk/year=2022/a.parquet", "sharelink123-456") == "/stk/year=2022/a.parquet"


def test_strip_private_parent_keeps_share_root_dir():
    # 分享根是 /我的资源/stk_mins_1min，私有上层 /我的资源 要被剥掉
    got = strip_prefix("/我的资源/stk_mins_1min/year=2022/2022.parquet", "/我的资源/stk_mins_1min")
    assert got == "/stk_mins_1min/year=2022/2022.parquet"


def test_strip_when_title_is_top_level():
    assert strip_prefix("/stk/a.txt", "/stk") == "/stk/a.txt"


def test_build_files_filters_dup_and_rejects_traversal():
    raw = [
        {"path": "/r/a.txt", "server_filename": "a.txt", "fs_id": 1, "size": "5", "md5": "m"},
        {"path": "/r/a.txt", "server_filename": "a.txt", "fs_id": 2, "size": "5"},
    ]
    files = build_files(raw, "/r")
    assert len(files) == 1 and files[0].size == 5 and files[0].rel == "/r/a.txt"
    with pytest.raises(BaiduError):
        build_files([{"path": "/x/../../etc/passwd", "server_filename": "passwd", "fs_id": 3}], "")


def test_signature_prefers_md5_then_mtime():
    from app.baidu.share import ShareFile
    assert ShareFile(1, "/a", 1, "a", md5="m", mtime=9).sig == "m"
    assert ShareFile(1, "/a", 1, "a", mtime=9).sig == "m9"
    assert ShareFile(1, "/a", 1, "a").sig == ""
