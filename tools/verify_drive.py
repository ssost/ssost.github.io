#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验城通网盘链接与专辑「编号 + 标题」是否一一对应。

三份数据交叉核对：
    data/tencent_ref.json  腾讯文档参考目录（编号 → 标题 + 网盘）
    data/posts.json        论坛抓取的新碟（编号 → 标题 + 网盘）
    data/details.js        前端详情包（弹窗实际渲染用）

用法：
    python tools/verify_drive.py            # 输出统计与问题清单
    python tools/verify_drive.py --strict   # 有问题返回非 0
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NO_RE = re.compile(r"\[(\d{5}|T\d{3,4})\]")


def norm(s: str) -> str:
    """去掉空白、标点与格式标记，便于比较标题（OST / O.S.T 视为同一）。"""
    s = re.sub(r"\s+", "", s or "")
    s = re.sub(r"[\[\(（【][^\]\)）】]*[\]\)）】]", "", s)
    s = re.sub(r"[·・.,，。、:：;；'\"\-—_]", "", s)
    return s.upper()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    ref_path = ROOT / "data" / "tencent_ref.json"
    posts_path = ROOT / "data" / "posts.json"
    details_path = ROOT / "data" / "details.js"

    if not ref_path.exists():
        print("✗ 缺少 data/tencent_ref.json")
        return 1
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    albums = ref.get("albums", {})

    posts = json.loads(posts_path.read_text(encoding="utf-8"))["posts"] if posts_path.exists() else []

    details: dict = {}
    if details_path.exists():
        raw = details_path.read_text(encoding="utf-8")
        try:
            details = json.loads(raw.split("=", 1)[1].rstrip().rstrip(";"))
        except Exception:  # noqa: BLE001
            details = {}

    problems: list[str] = []

    # 1) 参考数据：编号与标题一致性
    ref_link = ref_vip = ref_none = 0
    for no, entry in albums.items():
        dr = entry.get("drive") or {}
        if dr.get("link"):
            ref_link += 1
        elif dr.get("vip"):
            ref_vip += 1
        else:
            ref_none += 1
        title = entry.get("title", "")
        m = NO_RE.search(title)
        if not m:
            problems.append(f"参考 {no}：标题里没有编号 → {title[:50]}")
        elif m.group(1) != no:
            problems.append(f"参考 {no}：标题编号不匹配（{m.group(1)}）→ {title[:50]}")

    # 2) 帖子与参考的编号覆盖
    post_nos = {p.get("no") for p in posts if p.get("no")}
    missing = sorted(post_nos - set(albums))
    # 3) 网盘形态一致性
    shape_bad = 0
    for p in posts:
        dr = p.get("drive") or {}
        if dr and not (dr.get("link") or dr.get("vip") or dr.get("text")):
            shape_bad += 1
        if dr.get("text", "").startswith("SSOSTVIP") and not dr.get("vip"):
            shape_bad += 1

    # 4) 详情包与 posts 的 drive 一致
    detail_bad = 0
    for p in posts:
        d = details.get(p.get("id"))
        if not d:
            continue
        a = p.get("drive") or {}
        b = d.get("drive") or {}
        if bool(a.get("link")) != bool(b.get("link")):
            detail_bad += 1

    print(f"腾讯文档参考条目：{len(albums)}")
    print(f"  城通链接 {ref_link} 条 / 会员专享 {ref_vip} 条 / 无 {ref_none} 条")
    print(f"论坛新碟：{len(posts)} 条（编号 {len(post_nos)} 个）")
    print(f"  编号在参考里缺失：{len(missing)} 个 {missing[:12] if missing else ''}")
    print(f"网盘字段形态异常：{shape_bad} 条")
    print(f"详情包与新碟不一致：{detail_bad} 条")

    # 5) 抽查编号与标题是否真的对应
    #    判定分级：
    #      · 去掉艺人署名后，专辑主体（书名号内 / 括号外）一致 → 只是署名差异，链接仍对应
    #      · 专辑主体完全不同 → 可能是编号映射错位，必须报出来
    diff_only = 0
    for p in posts:
        no = p.get("no")
        if not no or no not in albums:
            continue
        ref_title = albums[no].get("title", "")
        post_title = p.get("fullTitle") or p.get("title", "")
        if not (ref_title and post_title):
            continue
        a, b = norm(ref_title), norm(post_title)
        if not (a and b):
            continue
        if a[:16] == b[:16]:
            continue
        # 提取专辑主体（书名号内容优先，否则取括号/首段之后的部分）
        def core(t: str) -> str:
            m = re.search(r"《(.+?)》", t)
            if m:
                return norm(m.group(1))
            # 无书名号：取最后一个中文括号/首尾空白之间较长的英文段
            parts = re.split(r"[（(]", t, maxsplit=1)
            return norm(parts[-1])[:18] if len(parts) > 1 else norm(t[8:])[:18]

        ca, cb = core(ref_title), core(post_title)
        if ca and cb and (ca[:10] == cb[:10] or ca[:10] in cb or cb[:10] in ca):
            diff_only += 1
            continue
        problems.append(
            f"编号 {no}：专辑主体对不上 参考「{ref_title[:42]}」vs 新碟「{post_title[:42]}」"
        )

    print(f"仅艺人署名/译名差异（链接仍对应）：{diff_only} 条")

    if problems:
        print(f"\n发现 {len(problems)} 个问题：")
        for line in problems[:20]:
            print("  · " + line)
    else:
        print("\n✓ 编号与标题全部对应，无异常")

    return 1 if (problems and args.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
