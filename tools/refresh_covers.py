#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只刷新封面，不重新抓取论坛。

用法：
    python tools/refresh_covers.py            # 补齐缺失封面；只压缩本次新下载的和明显过大的封面
    python tools/refresh_covers.py --limit 0  # 不限制数量
    python tools/refresh_covers.py --recompress-only  # 全量扫描并压缩已有封面，不下载

日常运行只处理“本次新下载的”和“体积或尺寸明显超出正常范围（>60KB / >420px）”的封面，
避免每次把全部封面重新解码再编码：既省运行时间，也避免反复重编码损失画质。
需要统一规整全部封面时再用 --recompress-only。

会把 data/posts.json 里的 cover 字段更新为本地路径（网易云 / QQ 音乐走直链白名单，
仅规整缩略尺寸），并重建站点的 site.js / albums*.js / details.js / catalog.js 数据包。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_posts import direct_cover_url, download_covers  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MIN_COVER_BYTES = 1000        # 小于此值视为损坏/占位图
MAX_COVER_BYTES = 60 * 1024   # 明显过大阈值：正常封面约 10~40KB
MAX_COVER_DIM = 420           # 超过该边长视为过大
MIN_SAVING_RATIO = 0.92       # 压缩后至少小 8% 才写回，避免反复微幅重编码损失画质


def _needs_compress(path: Path) -> bool:
    """快速判断封面是否“明显过大/损坏”，只读文件头，不做完整解码。"""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size < MIN_COVER_BYTES or size > MAX_COVER_BYTES:
        return True
    try:
        from PIL import Image
    except ImportError:
        return False
    try:
        with Image.open(path) as im:
            w, h = im.size
    except Exception:  # noqa: BLE001
        return True  # 打不开，交给 recompress 清理
    return max(w, h) > MAX_COVER_DIM


def recompress(cover_dir: Path, paths: list[Path] | None = None) -> tuple[int, int]:
    """压缩封面为 420px JPEG，顺带丢弃损坏文件。

    paths 为 None 时全量扫描 cover_dir；传入列表时只处理这些文件（日常按需模式）。
    """
    try:
        from PIL import Image
    except ImportError:
        print("未安装 Pillow，跳过压缩")
        return 0, 0
    files = list(cover_dir.glob("*.jpg")) if paths is None else list(paths)
    changed = 0
    removed = 0
    for path in files:
        if not path.exists():
            continue
        size = path.stat().st_size
        if size < MIN_COVER_BYTES:
            path.unlink()
            removed += 1
            continue
        try:
            with Image.open(path) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail((MAX_COVER_DIM, MAX_COVER_DIM))
                buf = io.BytesIO()
                rgb.save(buf, "JPEG", quality=78, optimize=True, progressive=True)
            data = buf.getvalue()
            if len(data) <= size * MIN_SAVING_RATIO:
                path.write_bytes(data)
                changed += 1
        except Exception:  # noqa: BLE001
            path.unlink()
            removed += 1
    return changed, removed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="最多新增下载多少张封面（0 = 不限）")
    parser.add_argument("--recompress-only", action="store_true", help="全量扫描并压缩，不下载")
    args = parser.parse_args()

    data_path = ROOT / "data" / "posts.json"
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    posts = payload.get("posts", [])
    cover_dir = ROOT / "assets" / "covers"
    cover_dir.mkdir(parents=True, exist_ok=True)

    if args.recompress_only:
        changed, removed = recompress(cover_dir)
        print(f"已全量扫描封面：压缩 {changed} 张、清理损坏 {removed} 张")
    else:
        before_names = {p.name for p in cover_dir.glob("*.jpg")}
        saved = download_covers(posts, cover_dir, workers=8, limit=args.limit)
        new_paths = [p for p in cover_dir.glob("*.jpg") if p.name not in before_names]
        new_names = {p.name for p in new_paths}
        # 日常按需：只处理本次新下载的 + 扫描发现明显过大/损坏的
        targets = new_paths + [
            p for p in cover_dir.glob("*.jpg")
            if p.name not in new_names and _needs_compress(p)
        ]
        changed, removed = recompress(cover_dir, targets)
        print(
            f"新增封面 {saved} 张；按需压缩 {changed} 张、清理损坏 {removed} 张"
            "（其余封面未改动，全量重压请用 --recompress-only）"
        )

    # 同步 cover 字段
    # 网易云 / QQ 音乐直链用规整后的原地址，不覆盖成本地路径（与 fetch_posts.py 白名单一致）
    for p in posts:
        source = p.get("coverSource", "") or ""
        direct = direct_cover_url(source)
        if direct:
            p["cover"] = direct
            continue
        dest = cover_dir / f"{p['id']}.jpg"
        p["cover"] = f"assets/covers/{dest.name}" if dest.exists() and dest.stat().st_size > 1000 else ""

    payload["meta"]["coverCount"] = sum(1 for p in posts if p.get("cover"))
    data_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    # 同步站点分包（site.js / albums*.js / details.js / catalog.js）
    from artist_index import artist_letter
    from site_payload import build_artist_index, write_site_files

    index = build_artist_index(posts, payload.get("catalog", []), artist_letter)
    payload["artists"] = index
    site_path, albums_path, details_path, catalog_path = write_site_files(
        payload, ROOT / "data", artist_letter, index
    )
    print(f"已更新数据：{payload['meta']['coverCount']} / {len(posts)} 张有封面（含直链）")
    print(f"已更新 {site_path.name}、{albums_path.name}、{details_path.name} 与 {catalog_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
