#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""站点数据包拆分与瘦身。

站点首屏只加载 data/site.js（艺人 / 新碟 / 类型 / 厂牌所需），
完整目录体积较大，放在 data/catalog.js 里由页面空闲时或滚动到目录区再异步加载。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BASE = "https://ssost.freeflarum.com"

# 与前端一致：这些泛化名不进入艺人索引
SKIP_ARTIST_RE = re.compile(
    r"^(原声带|韩国原声带|华语原声带|日本原声带|欧美原声带|原声音乐|Soundtrack|Various Artists|"
    r"群星|华语群星|韩国群星|日本群星|欧美群星|电视剧原声带|电影原声带|电视原声|电影原声)$",
    re.I,
)
VIP_TEXT = "SSOSTVIP成员查看(搜搜原声微信公众号私信：赞助)"


def build_artist_index(posts: list[dict], catalog: list[dict], letter_fn) -> list[dict]:
    """构建期算好艺人索引，前端直接用，省去运行时遍历。"""
    counts: dict[str, int] = {}
    for p in posts:
        for a in p.get("artists") or []:
            counts[a] = counts.get(a, 0) + 1
    for c in catalog:
        for a in c.get("artists") or []:
            counts[a] = counts.get(a, 0) + 1
    items = []
    for name, cnt in counts.items():
        if not name or SKIP_ARTIST_RE.match(name):
            continue
        items.append({"name": name, "count": cnt, "letter": letter_fn(name)})
    items.sort(key=lambda x: (-x["count"], x["name"]))
    return items


def trim_drive(drive: dict) -> dict:
    """会员专享条目只存标记，文字由前端统一渲染。"""
    drive = drive or {}
    link = str(drive.get("link") or "").strip()
    text = str(drive.get("text") or "").strip()
    if link:
        return {"link": link, "text": ""}
    if text.startswith("SSOSTVIP"):
        return {"link": "", "vip": 1}
    return {"link": "", "text": text}


def trim_post(p: dict) -> dict:
    """新碟条目瘦身：去掉 URL 冗余、外链封面源、时间戳等，前端用 id 拼链接。"""
    return {
        "id": p.get("id", ""),
        "no": p.get("no", ""),
        "title": p.get("title", ""),
        "fullTitle": p.get("fullTitle", ""),
        "artist": p.get("artist", ""),
        "artists": p.get("artists") or [],
        "cover": p.get("cover", ""),
        "tags": p.get("tags") or [],
        "format": p.get("format", ""),
        "year": p.get("year", ""),
        "label": p.get("label", ""),
        "summary": (p.get("summary") or "")[:160],
        "composer": p.get("composer", ""),
        "albumId": p.get("albumId", ""),
        "genre": p.get("genre", ""),
        "genres": p.get("genres") or [],
        "style": p.get("style", ""),
        "publisher": p.get("publisher", ""),
        "release": p.get("release", ""),
        "language": p.get("language", ""),
        "category": p.get("category", ""),
        "singers": p.get("singers") or [],
        "drive": trim_drive(p.get("drive") or {}),
    }


def trim_catalog(c: dict) -> dict:
    """目录条目瘦身：只保留列表里真正显示的字段。"""
    return {
        "no": c.get("no", ""),
        "artist": c.get("artist", ""),
        "artists": c.get("artists") or [],
        "album": c.get("album", ""),
        "english": c.get("english", ""),
        "format": c.get("format", ""),
        "formats": c.get("formats") or [],
        "formatText": c.get("formatText", ""),
        "year": c.get("year", ""),
        "url": c.get("url", ""),
    }


def write_site_files(
    payload: dict, out_dir: Path, letter_fn, artist_index: list[dict] | None = None
) -> tuple[Path, Path]:
    """输出 data/site.js 与 data/catalog.js。"""
    posts = payload.get("posts", [])
    catalog = payload.get("catalog", [])
    meta = payload.get("meta", {})

    site = {
        "meta": meta,
        "artists": artist_index if artist_index is not None else payload.get("artists", []),
        "artistAliases": payload.get("artistAliases", {}),
        "posts": [trim_post(p) for p in posts],
    }
    site_path = out_dir / "site.js"
    site_path.write_text(
        "window.SSOST_DATA=" + json.dumps(site, ensure_ascii=False) + ";\n", encoding="utf-8"
    )

    catalog_path = out_dir / "catalog.js"
    catalog_path.write_text(
        "window.SSOST_CATALOG="
        + json.dumps([trim_catalog(c) for c in catalog], ensure_ascii=False)
        + ";\n",
        encoding="utf-8",
    )
    return site_path, catalog_path
