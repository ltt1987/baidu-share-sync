"""内存版网盘，用来测试同步引擎。模拟百度行为：转存遇到同名会拒绝，move+overwrite 会替换。"""
from __future__ import annotations

from app import paths
from app.baidu.errors import BaiduError, DuplicateName
from app.baidu.pan import RemoteEntry
from app.baidu.share import ShareContext, ShareFile


class FakePan:
    def __init__(self) -> None:
        self.files: dict[str, int] = {}          # 网盘路径 -> size
        self.dirs: set[str] = {"/"}
        self.share: dict[int, ShareFile] = {}    # fs_id -> 分享文件
        self.fail_transfer_to: set[str] = set()  # 这些目录的转存会"成功返回但什么都没落盘"
        self.fail_move = False
        self.calls: list[tuple] = []

    # 供测试装配
    def put(self, path: str, size: int) -> None:
        path = paths.norm_remote(path)
        self.files[path] = size
        p = path.rsplit("/", 1)[0] or "/"
        while p != "/":
            self.dirs.add(p)
            p = p.rsplit("/", 1)[0] or "/"

    async def list_dir(self, d: str):
        d = paths.norm_remote(d)
        if d not in self.dirs:
            return None
        out = []
        for p, size in self.files.items():
            if (p.rsplit("/", 1)[0] or "/") == d:
                out.append(RemoteEntry(p, p.rsplit("/", 1)[1], False, size))
        for sd in self.dirs:
            if sd != "/" and (sd.rsplit("/", 1)[0] or "/") == d:
                out.append(RemoteEntry(sd, sd.rsplit("/", 1)[1], True, 0))
        return out

    async def scan_tree(self, root, wanted):
        return {d: (None if (e := await self.list_dir(d)) is None else {x.name: x for x in e}) for d in wanted}

    async def mkdirs(self, path: str):
        cur = ""
        for seg in [s for s in paths.norm_remote(path).split("/") if s]:
            cur += "/" + seg
            self.dirs.add(cur)

    async def transfer(self, ctx, fs_ids, dest_dir):
        self.calls.append(("transfer", tuple(fs_ids), dest_dir))
        if dest_dir not in self.dirs:
            raise BaiduError("目标目录不存在")
        dup = [i for i in fs_ids if f"{dest_dir}/{self.share[i].name}" in self.files]
        if dup:
            raise DuplicateName("同名")
        if dest_dir in self.fail_transfer_to:
            return  # 假成功：百度说成功但没落盘
        for i in fs_ids:
            self.put(f"{dest_dir}/{self.share[i].name}", self.share[i].size)

    async def move_overwrite(self, moves):
        self.calls.append(("move", tuple(moves)))
        if self.fail_move:
            raise BaiduError("move 失败")
        for src, dest, newname in moves:
            size = self.files.pop(src)
            self.put(f"{dest}/{newname}", size)

    async def delete(self, remote_paths):
        self.calls.append(("delete", tuple(remote_paths)))
        for rp in remote_paths:
            for p in [p for p in self.files if p == rp or p.startswith(rp + "/")]:
                del self.files[p]
            self.dirs = {d for d in self.dirs if not (d == rp or d.startswith(rp + "/"))}


def make_share(*specs: tuple[str, int, str]) -> tuple[ShareContext, dict[int, ShareFile]]:
    files = []
    for n, (rel, size, md5) in enumerate(specs, start=1000):
        files.append(ShareFile(fs_id=n, rel=rel, size=size, name=rel.rsplit("/", 1)[1], md5=md5))
    ctx = ShareContext("1abc", "1", "2", "2", "tok")
    ctx.files = files
    return ctx, {f.fs_id: f for f in files}
