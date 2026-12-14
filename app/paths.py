"""网盘路径工具。网盘路径一律使用 / 分隔、以 / 开头、无尾部 /。"""
from __future__ import annotations


def norm_remote(path: str) -> str:
    segs = [s for s in path.replace("\\", "/").split("/") if s and s != "."]
    if any(s == ".." for s in segs):
        raise ValueError("路径不允许包含 ..")
    return "/" + "/".join(segs)


def join_remote(base: str, rel: str) -> str:
    base = norm_remote(base)
    rel = rel.strip("/")
    if not rel:
        return base
    return norm_remote(base + "/" + rel)


def parent_rel(rel: str) -> str:
    """'/a/b/c.txt' -> '/a/b'；'/c.txt' -> ''（空串代表目标根目录）。"""
    rel = "/" + rel.strip("/")
    head = rel.rsplit("/", 1)[0]
    return head


def safe_rel(rel: str) -> str | None:
    """规整分享内相对路径；含 .. 或为空返回 None。"""
    segs = [s for s in rel.replace("\\", "/").split("/") if s and s != "."]
    if not segs or any(s == ".." for s in segs):
        return None
    return "/" + "/".join(segs)
