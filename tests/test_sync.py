import pytest

from app import config
from app.db import DB
from app.sync import ADD, FAILED, OK, OVERWRITE, SKIP, SyncRunner, decide
from tests.fakes import FakePan, make_share

ROOT = "/stk"


@pytest.fixture
def db():
    d = DB(":memory:")
    return d


def setup(db, specs, existing=None):
    pan = FakePan()
    ctx, pan.share = make_share(*specs)
    for p, s in (existing or {}).items():
        pan.put(p, s)
    sub = db.sub_create(name="t", share_url="u", target_path=ROOT)
    return pan, ctx, sub


async def run(db, pan, ctx, sub, dry=False):
    runner = SyncRunner(db, pan, ctx, sub, dry=dry)
    rid = db.run_start(sub["id"], dry)
    status, msg = await runner.run(rid)
    db.run_finish(rid, status, runner.counts, msg)
    return status, db.run_get(rid)


def by_rel(run_row):
    return {i["rel"]: i for i in run_row["items"]}


async def test_new_file_is_added(db):
    pan, ctx, sub = setup(db, [("/y=2026/a.parquet", 10, "m1")])
    status, r = await run(db, pan, ctx, sub)
    assert status == "success"
    assert pan.files["/stk/y=2026/a.parquet"] == 10
    assert by_rel(r)["/y=2026/a.parquet"]["action"] == ADD
    assert r["added"] == 1


async def test_existing_same_size_is_skipped_and_untouched(db):
    pan, ctx, sub = setup(db, [("/a.txt", 5, "m1")], {"/stk/a.txt": 5})
    status, r = await run(db, pan, ctx, sub)
    assert status == "success"
    assert by_rel(r)["/a.txt"]["action"] == SKIP
    assert r["skipped"] == 1 and pan.calls == []  # 没有任何写操作


async def test_changed_size_is_overwritten(db):
    pan, ctx, sub = setup(db, [("/y/2025.parquet", 200, "m2")], {"/stk/y/2025.parquet": 100})
    status, r = await run(db, pan, ctx, sub)
    assert status == "success"
    assert pan.files["/stk/y/2025.parquet"] == 200
    assert by_rel(r)["/y/2025.parquet"]["action"] == OVERWRITE
    assert r["overwritten"] == 1
    # 暂存目录已清理
    assert not any(p.startswith("/.share-sync-tmp") for p in pan.files)
    # 本次的暂存子目录已删除，只剩（无害的）固定根目录
    assert [d for d in pan.dirs if d.startswith("/.share-sync-tmp")] == ["/.share-sync-tmp"]


async def test_same_size_but_signature_changed_is_overwritten(db):
    pan, ctx, sub = setup(db, [("/a.bin", 8, "new")], {"/stk/a.bin": 8})
    db.states_put(sub["id"], [("/a.bin", 8, "old")])
    status, r = await run(db, pan, ctx, sub)
    assert by_rel(r)["/a.bin"]["action"] == OVERWRITE and r["overwritten"] == 1


async def test_first_run_without_state_does_not_overwrite_same_size(db):
    pan, ctx, sub = setup(db, [("/a.bin", 8, "new")], {"/stk/a.bin": 8})
    status, r = await run(db, pan, ctx, sub)
    assert by_rel(r)["/a.bin"]["action"] == SKIP
    # 补记了签名，下一轮才能检测变化
    assert db.states_get(sub["id"])["/a.bin"]["sig"] == "new"


async def test_fake_success_transfer_is_reported_as_failed(db):
    """百度返回成功但文件没落盘 —— 这正是原项目的 bug，这里必须判失败。"""
    pan, ctx, sub = setup(db, [("/y/a.txt", 3, "m")])
    pan.fail_transfer_to = {"/stk/y"}
    status, r = await run(db, pan, ctx, sub)
    assert status == "partial"
    item = by_rel(r)["/y/a.txt"]
    assert item["status"] == FAILED and "未在网盘找到" in item["error"]
    assert r["failed"] == 1 and r["added"] == 0
    assert db.states_get(sub["id"]) == {}  # 失败的不记录状态，下轮会重试


async def test_overwrite_stage_failure_keeps_old_file(db):
    pan, ctx, sub = setup(db, [("/y/a.txt", 9, "m")], {"/stk/y/a.txt": 4})
    pan.fail_transfer_to = {d for d in ["/.share-sync-tmp"]}  # 不匹配实际目录，下面单独模拟
    orig = pan.transfer

    async def no_land(ctx_, ids, dest):
        if dest.startswith("/.share-sync-tmp"):
            return
        await orig(ctx_, ids, dest)

    pan.transfer = no_land
    status, r = await run(db, pan, ctx, sub)
    assert status == "partial"
    assert pan.files["/stk/y/a.txt"] == 4  # 旧文件原样保留
    assert by_rel(r)["/y/a.txt"]["status"] == FAILED


async def test_move_failure_is_failed_and_old_file_kept(db):
    pan, ctx, sub = setup(db, [("/y/a.txt", 9, "m")], {"/stk/y/a.txt": 4})
    pan.fail_move = True
    status, r = await run(db, pan, ctx, sub)
    assert status == "partial"
    assert pan.files["/stk/y/a.txt"] == 4
    assert "覆盖移动失败" in by_rel(r)["/y/a.txt"]["error"]


async def test_mixed_run_matches_user_scenario(db):
    """复刻截图场景：3 个已有文件变大 + 1 个新文件 + 其余不变。"""
    specs = [
        ("/stk_mins_1min/year=2022/2022.parquet", 120, "a"),
        ("/stk_mins_1min/year=2024/2024.parquet", 240, "b"),
        ("/stk_mins_1min/year=2025/2025.parquet", 360, "c"),
        ("/stk_mins_1min/year=2026/month=12/day=11/20261211.parquet", 50, "d"),
        ("/stk_mins_1min/year=2021/2021.parquet", 77, "e"),
    ]
    existing = {
        "/stk/stk_mins_1min/year=2022/2022.parquet": 100,
        "/stk/stk_mins_1min/year=2024/2024.parquet": 200,
        "/stk/stk_mins_1min/year=2025/2025.parquet": 300,
        "/stk/stk_mins_1min/year=2021/2021.parquet": 77,
    }
    pan, ctx, sub = setup(db, specs, existing)
    status, r = await run(db, pan, ctx, sub)
    assert status == "success"
    assert (r["added"], r["overwritten"], r["skipped"], r["failed"]) == (1, 3, 1, 0)
    for p, size in [(s[0], s[1]) for s in specs]:
        assert pan.files["/stk" + p] == size


async def test_dry_run_changes_nothing(db):
    pan, ctx, sub = setup(db, [("/n.txt", 1, "m"), ("/o.txt", 9, "m")], {"/stk/o.txt": 2})
    status, r = await run(db, pan, ctx, sub, dry=True)
    assert pan.calls == [] and pan.files == {"/stk/o.txt": 2}
    assert {i["action"] for i in r["items"]} == {ADD, OVERWRITE}
    assert all(i["status"] == "planned" for i in r["items"])


async def test_batching_splits_large_groups(db, monkeypatch):
    monkeypatch.setattr(config, "TRANSFER_BATCH", 2)
    pan, ctx, sub = setup(db, [(f"/d/{i}.txt", 1, "m") for i in range(5)])
    status, r = await run(db, pan, ctx, sub)
    assert status == "success" and r["added"] == 5
    assert len([c for c in pan.calls if c[0] == "transfer"]) == 3


def test_decide_dir_conflict_goes_to_overwrite():
    from app.baidu.pan import RemoteEntry
    from app.baidu.share import ShareFile

    f = ShareFile(1, "/x", 1, "x")
    plan = decide([f], "/r", {"/r": {"x": RemoteEntry("/r/x", "x", True, 0)}}, {})
    assert plan.overwrite == [f]
