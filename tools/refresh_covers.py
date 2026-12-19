#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只刷新封面，不重新抓取论坛。

用法：
    python tools/refresh_covers.py            # 补齐缺失封面并压缩到 420px
    python tools/refresh_covers.py --limit 0  # 不限制数量
    python tools/refresh_covers.py --recompress-only  # 只压缩已有封面，不下载

会把 data/posts.json 与 data/posts.js 里的 cover 字段更新为本地路径。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_posts import download_covers  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def recompress(cover_dir: Path) -> int:
    """把已有封面统一压缩为 420px JPEG，顺带丢弃损坏文件。"""
    try:
        from PIL import Image
    except ImportError:
        print("未安装 Pillow，跳过压缩")
        return 0
    changed = 0
    removed = 0
    for path in list(cover_dir.glob("*.jpg")):
        size = path.stat().st_size
        if size < 1000:
            path.unlink()
            removed += 1
            continue
        try:
            with Image.open(path) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail((420, 420))
                buf = io.BytesIO()
                rgb.save(buf, "JPEG", quality=78, optimize=True, progressive=True)
            data = buf.getvalue()
            if len(data) < size:
                path.write_bytes(data)
                changed += 1
        except Exception:  # noqa: BLE001
            path.unlink()
            removed += 1
    print(f"已压缩 {changed} 张封面，清理损坏 {removed} 张")
    return changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="最多新增下载多少张封面（0 = 不限）")
    parser.add_argument("--recompress-only", action="store_true", help="只压缩，不下载")
    args = parser.parse_args()

    data_path = ROOT / "data" / "posts.json"
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    posts = payload.get("posts", [])
    cover_dir = ROOT / "assets" / "covers"
    cover_dir.mkdir(parents=True, exist_ok=True)

    if args.recompress_only:
        recompress(cover_dir)
    else:
        saved = download_covers(posts, cover_dir, workers=8, limit=args.limit)
        print(f"新增封面 {saved} 张")
        recompress(cover_dir)

    # 同步 cover 字段
    # 网易云直链直接用原地址，不覆盖成本地路径（与 fetch_posts.py 的分流一致）
    for p in posts:
        source = p.get("coverSource", "") or ""
        if "music.126.net" in source.lower():
            p["cover"] = source
            continue
        dest = cover_dir / f"{p['id']}.jpg"
        p["cover"] = f"assets/covers/{dest.name}" if dest.exists() and dest.stat().st_size > 1000 else ""

    payload["meta"]["coverCount"] = sum(1 for p in posts if p.get("cover"))
    data_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 同步站点分包（site.js / details.js / catalog.js）
    from artist_index import artist_letter
    from site_payload import build_artist_index, write_site_files

    index = build_artist_index(posts, payload.get("catalog", []), artist_letter)
    payload["artists"] = index
    site_path, albums_path, details_path, catalog_path = write_site_files(
        payload, ROOT / "data", artist_letter, index
    )
    print(f"已更新数据：{payload['meta']['coverCount']} / {len(posts)} 张有本地封面")
    print(f"已更新 {site_path.name}、{albums_path.name}、{details_path.name} 与 {catalog_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
