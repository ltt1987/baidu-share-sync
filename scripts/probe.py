"""真实接口冒烟测试（只读，不改动网盘）。

用法：
  .venv/bin/python scripts/probe.py --bduss XXX --stoken YYY \
      --url 'https://pan.baidu.com/s/1xxxx?pwd=abcd' --target /我的资源/xxx

作用：验证登录有效、分享可打开、文件列表与路径解析正确、
分享是否返回 md5、目标目录列表是否可读，并打印"若真实运行将新增/覆盖/跳过"的统计。
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import paths  # noqa: E402
from app.baidu import auth, share  # noqa: E402
from app.baidu.pan import Pan  # noqa: E402
from app.baidu.session import Session  # noqa: E402
from app.sync import decide  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bduss", required=True)
    ap.add_argument("--stoken", default="")
    ap.add_argument("--url", required=True)
    ap.add_argument("--pwd", default="")
    ap.add_argument("--target", required=True)
    a = ap.parse_args()

    cookies = {"BDUSS": a.bduss}
    if a.stoken:
        cookies["STOKEN"] = a.stoken
    s = Session(cookies)
    try:
        info = await auth.fetch_user_info(s)
        print(f"[1] 登录有效: {info['name']} (uk={info['uk']})")
        await s.ensure_bdstoken()
        print(f"[2] bdstoken 获取成功: {s.bdstoken[:6]}…")

        key, pwd = share.parse_share_url(a.url, a.pwd)
        ctx = await share.open_share(s, key, pwd)
        print(f"[3] 分享已打开: shareid={ctx.shareid} randsk={'有' if ctx.randsk else '无'}")
        files = await share.list_all_files(s, ctx)
        print(f"[4] 分享内文件 {len(files)} 个, root_title={ctx.root_title!r}")
        for f in files[:5]:
            print(f"      {f.rel}  size={f.size} md5={f.md5 or '(无)'} mtime={f.mtime}")
        with_md5 = sum(1 for f in files if f.md5)
        print(f"    其中带 md5 的: {with_md5}/{len(files)}"
              + ("  ← 没有 md5 时，仅靠大小+修改时间判断内容变化" if with_md5 == 0 else ""))

        root = paths.norm_remote(a.target)
        pan = Pan(s)
        parents = {paths.join_remote(root, paths.parent_rel(f.rel)) for f in files}
        remote = await pan.scan_tree(root, parents)
        missing_dirs = sum(1 for v in remote.values() if v is None)
        print(f"[5] 目标目录读取成功: 涉及 {len(parents)} 个目录, 其中不存在 {missing_dirs} 个")

        plan = decide(files, root, remote, {})
        print(f"[6] 若真实运行: 新增 {len(plan.add)}  覆盖 {len(plan.overwrite)}  跳过 {len(plan.skip)}")
        for f in plan.overwrite[:10]:
            print(f"      覆盖 {f.rel}")
        for f in plan.add[:10]:
            print(f"      新增 {f.rel}")
    finally:
        await s.close()


asyncio.run(main())
