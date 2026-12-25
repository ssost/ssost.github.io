#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从已有的 data/posts.json 重新生成站点数据包（site.js / albums*.js / details.js / catalog.js），
不重新抓取论坛。

用法：
    python tools/split_payload.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from artist_index import artist_letter  # noqa: E402
from site_payload import build_artist_index, write_site_files  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    data_path = ROOT / "data" / "posts.json"
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    posts = payload.get("posts", [])
    catalog = payload.get("catalog", [])
    index = build_artist_index(posts, catalog, artist_letter)
    payload["artists"] = index
    site_path, albums_path, details_path, catalog_path = write_site_files(
        payload, ROOT / "data", artist_letter, index
    )
    print(f"✓ {site_path.name}：{site_path.stat().st_size/1024:.0f} KB"
          f"（{len(index)} 位艺人 + 标签/厂牌/类型统计）")
    print(f"✓ {albums_path.name}：{albums_path.stat().st_size/1024:.0f} KB（专辑列表首片）")
    print(f"✓ {details_path.name}：{details_path.stat().st_size/1024:.0f} KB（弹窗详情）")
    print(f"✓ {catalog_path.name}：{catalog_path.stat().st_size/1024:.0f} KB（{len(catalog)} 条目录）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
