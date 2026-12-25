#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""站点数据包拆分与瘦身。

输出的数据包分工：
    data/site.js      首屏核心：艺人索引、别名、标签/厂牌/类型统计（25 KB gzip）
    data/albums.js + albums1..N.js  专辑列表：每片 200 帖，首片随即加载，其余按需续传
    data/details.js   弹窗详情：简介、完整标题、网盘信息（之后由 split_details.py 拆成按 ID 的小文件）
    data/catalog.js   完整目录：滚动到目录区时加载

首屏只传核心索引，专辑与目录随滚动/点击逐步补齐，手机端打开明显更快。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BASE = "https://ssost.freeflarum.com"

# 与前端一致：这些泛化名不进入艺人索引
# Soundtrack / Soundtracks 已在抓取端统一归档为 Various Artists，
# Various Artists 本身要出现在艺人索引里（用户要求），故不再跳过。
SKIP_ARTIST_RE = re.compile(
    r"^(原声带|韩国原声带|华语原声带|日本原声带|欧美原声带|原声音乐|Soundtracks?|"
    r"群星|华语群星|韩国群星|日本群星|欧美群星|电视剧原声带|电影原声带|电视原声|电影原声)$",
    re.I,
)
VIP_TEXT = "SSOSTVIP成员查看(搜搜原声微信公众号私信：赞助)"

# 新碟列表（首屏）需要的字段：卡片展示 + 标签/类型/厂牌筛选
LIST_FIELDS = (
    "id", "no", "title", "artist", "artists", "cover",
    "tags", "format", "year", "label", "labels", "release", "genres",
)

# 弹窗详情专属字段：按需加载
DETAIL_FIELDS = (
    "fullTitle", "tracks", "drive", "singers", "composer", "translation", "soundEffect",
    "region", "representative", "artist", "artists", "label", "labels",
    "albumId", "genre", "style", "publisher", "language", "category",
)

# 专辑列表分片大小
ALBUM_CHUNK = 200


def build_artist_index(posts: list[dict], catalog: list[dict], letter_fn) -> list[dict]:
    """构建期算好艺人索引，前端直接用，省去运行时遍历。

    同一张专辑在 posts 与 catalog 各出现一次，简单累加会让数字翻倍。
    改为按专辑编号去重：每位艺人统计其关联的不重复专辑数。
    这样既保留只在 catalog 里写了艺人的条目（异写名，如「菅野洋子」），
    又不会把同一张专辑数两遍。
    """
    album_sets: dict[str, set[str]] = {}

    def add(name: str, no: str) -> None:
        if not name:
            return
        album_sets.setdefault(name, set()).add(str(no))

    for p in posts:
        no = p.get("no") or p.get("id") or ""
        for a in p.get("artists") or []:
            add(a, no)
    for c in catalog:
        no = c.get("no") or ""
        for a in c.get("artists") or []:
            add(a, no)

    counts = {name: len(nos) for name, nos in album_sets.items()}
    items = []
    for name, cnt in counts.items():
        if not name or SKIP_ARTIST_RE.match(name):
            continue
        items.append({"name": name, "count": cnt, "letter": letter_fn(name)})
    items.sort(key=lambda x: (-x["count"], x["name"]))
    return items


def build_label_index(labels: dict[str, int], letter_fn) -> list[dict]:
    """厂牌索引：附带首字母（中文取拼音首字母，其余取首字符大写）。"""
    items = []
    for name, cnt in labels.items():
        if not name:
            continue
        items.append({"name": name, "count": cnt, "letter": letter_fn(name)})
    items.sort(key=lambda x: (-x["count"], x["name"]))
    return items


def build_counts(posts: list[dict]) -> dict[str, dict[str, int]]:
    """构建期统计标签 / 厂牌 / 类型，前端直接用，无需遍历全部专辑。"""
    tags: dict[str, int] = {}
    labels: dict[str, int] = {}
    genres: dict[str, int] = {}
    for p in posts:
        for t in p.get("tags") or []:
            tags[t] = tags.get(t, 0) + 1
        # 厂牌可能多家并列（如「㈜블렌딩, ㈜싱크팝」）：按多值列表逐个统计，
        # 旧数据只有单值 label 时回退用它
        label_list = p.get("labels") or []
        if not label_list:
            single = str(p.get("label") or "").strip()
            label_list = [single] if single else []
        for name in label_list:
            name = str(name).strip()
            if name:
                labels[name] = labels.get(name, 0) + 1
        for g in p.get("genres") or []:
            genres[g] = genres.get(g, 0) + 1
    return {"tagCounts": tags, "labelCounts": labels, "genreCounts": genres}


def trim_drive(drive: dict) -> dict:
    """会员专享条目只存标记，文字由前端统一渲染。"""
    drive = drive or {}
    link = str(drive.get("link") or "").strip()
    text = str(drive.get("text") or "").strip()
    if link:
        return {"link": link, "text": ""}
    if drive.get("vip") or text.startswith("SSOSTVIP"):
        out = {"link": "", "vip": 1}
        tip = str(drive.get("tipLink") or drive.get("hint") or "").strip()
        if tip and not tip.startswith("javascript:"):
            out["tipLink"] = tip
        return out
    return {"link": "", "text": text}


def trim_post(p: dict) -> dict:
    """新碟列表条目：只保留卡片与筛选需要的字段。"""
    out = {}
    for key in LIST_FIELDS:
        out[key] = p.get(key, "") if key != "genres" else (p.get("genres") or [])
    return out


def trim_detail(p: dict) -> dict:
    """弹窗详情条目。"""
    out = {}
    for key in DETAIL_FIELDS:
        if key == "drive":
            out[key] = trim_drive(p.get("drive") or {})
        elif key == "tracks":
            # 曲目列表：保留完整分行（弹窗内滚动查看），限制单条与总长防止异常膨胀
            tracks = p.get("tracks") or ""
            if isinstance(tracks, str):
                out[key] = tracks[:3000]
            else:
                out[key] = ""
        else:
            out[key] = p.get(key, "") if key != "singers" else (p.get("singers") or [])
    return out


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


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_site_files(
    payload: dict, out_dir: Path, letter_fn, artist_index: list[dict] | None = None
) -> tuple[Path, Path, Path, Path]:
    """输出 data/site.js、data/albums.js、data/details.js 与 data/catalog.js。"""
    posts = payload.get("posts", [])
    catalog = payload.get("catalog", [])
    meta = payload.get("meta", {})

    # 1) 首屏核心：索引与统计，不含专辑列表
    meta = dict(meta)
    meta["albumChunks"] = max(1, (len(posts) + ALBUM_CHUNK - 1) // ALBUM_CHUNK)
    core = {
        "meta": meta,
        "artists": artist_index if artist_index is not None else payload.get("artists", []),
        "artistAliases": payload.get("artistAliases", {}),
    }
    counts = build_counts(posts)
    core.update(counts)
    core["labelIndex"] = build_label_index(counts["labelCounts"], letter_fn)
    # 合集类标签（Collection/艺人/厂牌/音效）专辑很少却散落在靠后分片，
    # 首次点这类筛选要现下分片、慢网下要等数秒。把它们的列表字段内联进
    # 首屏 site.js（仅约 1KB），点合集/子标签零请求即可渲染。
    collection_tags = ("Collection", "Artist", "Label", "SoundEffect")
    sparse = [
        trim_post(p) for p in posts
        if any(t in (p.get("tags") or []) for t in collection_tags)
    ]
    if sparse:
        core["sparseTagPosts"] = sparse
    site_path = out_dir / "site.js"
    site_path.write_text("window.SSOST_DATA=" + dumps(core) + ";\n", encoding="utf-8", newline="\n")

    # 2) 专辑列表分片：首片紧随首屏加载，其余在用户展开时续传
    chunks: list[Path] = []
    for idx in range(0, len(posts), ALBUM_CHUNK):
        part = posts[idx: idx + ALBUM_CHUNK]
        name = "albums.js" if idx == 0 else f"albums{idx // ALBUM_CHUNK}.js"
        path = out_dir / name
        path.write_text(
            "window.SSOST_ALBUMS=(window.SSOST_ALBUMS||[]).concat("
            + dumps([trim_post(p) for p in part])
            + ");\n",
            encoding="utf-8",
            newline="\n",
        )
        chunks.append(path)

    # 3) 弹窗详情
    details = {str(p.get("id", "")): trim_detail(p) for p in posts}
    details_path = out_dir / "details.js"
    details_path.write_text("window.SSOST_DETAILS=" + dumps(details) + ";\n", encoding="utf-8", newline="\n")

    # 4) 完整目录
    catalog_path = out_dir / "catalog.js"
    catalog_path.write_text(
        "window.SSOST_CATALOG=" + dumps([trim_catalog(c) for c in catalog]) + ";\n",
        encoding="utf-8",
        newline="\n",
    )
    return site_path, chunks[0], details_path, catalog_path
