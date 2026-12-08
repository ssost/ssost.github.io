#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地一次性：把异写名归并应用到现有 posts.json，并重新生成站点数据包。

不重新抓论坛，只用本地数据。用途是先本地对比效果，确认后再部署。

步骤：
  1. 读 data/posts.json
  2. 用 build_artist_canonical() 拿到归并映射（含 SAFE_VARIANT_MERGE）
  3. 统一所有 posts/catalog 的 artists/artist 字段写法
  4. 合并进 artistAliases（弱写法 -> 规范名），供前端搜索命中
  5. 重建艺人索引（build_artist_index 已按编号去重）
  6. 重新生成 site.js / albums*.js / details.js / catalog.js
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from artist_index import (  # noqa: E402
    artist_letter,
    build_artist_canonical,
    canonical_artist,
    split_alias,
)
from site_payload import (  # noqa: E402
    SKIP_ARTIST_RE,
    build_artist_index,
    write_site_files,
)

POSTS = ROOT / "data" / "posts.json"


def main() -> None:
    payload = json.loads(POSTS.read_text(encoding="utf-8"))
    posts = payload["posts"]
    catalog = payload["catalog"]

    # 1) 收集所有艺人写法
    raws: set[str] = set()
    for p in posts:
        raws.update(p.get("artists") or [])
    for c in catalog:
        raws.update(c.get("artists") or [])

    mapping = build_artist_canonical(raws)

    # 2) 统一 posts/catalog 写法
    changed_posts = 0
    for p in posts:
        arts: list[str] = []
        for a in p.get("artists") or []:
            ca = mapping.get(a, a)
            if ca not in arts:
                arts.append(ca)
        if arts != (p.get("artists") or []):
            changed_posts += 1
        p["artists"] = arts
        if arts:
            p["artist"] = arts[0]
    changed_cat = 0
    for c in catalog:
        arts = []
        for a in c.get("artists") or []:
            ca = mapping.get(a, a)
            if ca not in arts:
                arts.append(ca)
        if arts != (c.get("artists") or []):
            changed_cat += 1
        c["artists"] = arts
        if arts:
            c["artist"] = arts[0]

    # 3) 合并 artistAliases：原有别名 + 新归并映射
    aliases = dict(payload.get("artistAliases") or {})
    for k, v in mapping.items():
        aliases[k] = v
    # 让所有别名指向最终规范名（链式解析，避免 A->B->C 时搜索停在 B）
    def resolve(name: str) -> str:
        seen: set[str] = set()
        while name in mapping and name not in seen:
            seen.add(name)
            name = mapping[name]
        return name
    for k in list(aliases):
        aliases[k] = resolve(aliases[k])
    payload["artistAliases"] = aliases

    # 4) 重建艺人索引（按编号去重 + 异写归并后的写法）
    artist_index = build_artist_index(posts, catalog, artist_letter)

    # 5) 回写 posts.json（保留原字段结构）
    payload["artists"] = artist_index
    payload["artistLetters"] = {
        a["name"]: a["letter"] for a in artist_index if a.get("letter")
    }
    POSTS.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 6) 重新生成站点数据包
    payload["artists"] = artist_index
    write_site_files(payload, ROOT / "data", artist_letter, artist_index)

    print(f"归并映射：{len(raws)} 个写法 -> {len(set(mapping.values()))} 位艺人", flush=True)
    print(f"posts 写法变更：{changed_posts} 条；catalog 写法变更：{changed_cat} 条", flush=True)
    print(f"艺人索引：{len(artist_index)} 位", flush=True)
    print(f"artistAliases：{len(aliases)} 条", flush=True)
    # 输出几个关键艺人的数字
    by_name = {a["name"]: a["count"] for a in artist_index}
    for name in ["陈致逸", "Hans Zimmer", "Steve Jablonsky", "喜多郎（Kitaro）", "구자완（Jawan Koo）"]:
        print(f"  {name}: {by_name.get(name, '(无)')}", flush=True)


if __name__ == "__main__":
    main()
