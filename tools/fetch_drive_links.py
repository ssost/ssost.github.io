#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时刷新腾讯文档《搜搜原声SSOST》里的城通网盘链接（GitHub Actions 用）。

背景
----
新碟详情弹窗里的「城通网盘下载」按钮与「SSOSTVIP成员查看」提示，都来自腾讯文档
智能表格 DQnRNc0xUY1doE1Z 的「城通网盘链接」列，按专辑编号（[01030] / [T0001]）对应。

本脚本做两件事：
  1. 拉取文档最新数据，按「编号 + 标题」双重校验后写入 data/tencent_ref.json；
  2. 把网盘信息按编号同步到 data/posts.json 的每条新碟（弹窗据此渲染）。

鉴权
----
本脚本只负责「把已有快照同步到站点数据」，不直接联网抓文档。
真正抓取腾讯文档的是 tools/fetch_tencent_ref.py（MCP token 全自动）：

     python tools/fetch_tencent_ref.py        # 抓文档，写入 data/tencent_ref.json
     python tools/fetch_drive_links.py --apply-only   # 同步到 posts.json + details.js

GitHub Actions 里由 Secret `TDOC_OAUTH_ACCESS_TOKEN` 提供 token；
本机在 WorkBuddy 环境中运行时由宿主注入。未抓到数据时脚本保留仓库内快照，
不会让同步任务失败。

抓取结果一律按「编号 + 标题」双重校验：
编号对不上或标题不一致的条目会被跳过并打印出来，不会张冠李戴。

用法
----
    python tools/fetch_drive_links.py            # 刷新（失败保留快照）
    python tools/fetch_drive_links.py --check    # 只看当前快照统计
    python tools/fetch_drive_links.py --strict   # 拉取失败时返回非 0（用于手动排查）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF_PATH = ROOT / "data" / "tencent_ref.json"
POSTS_PATH = ROOT / "data" / "posts.json"
DOC_ID = "DQnRNc0xUY1doE1Z"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

NO_RE = re.compile(r"\[(\d{5}|T\d{3,4})\]")
CT_RE = re.compile(r"https?://url\d+\.ctfile\.com/[^\s\"'<>\\]+")
VIP_RE = re.compile(r"SSOSTVIP[^\"'<>\\]*")
VIP_TEXT = "SSOSTVIP成员查看(搜搜原声微信公众号私信：赞助)"


# ---------------------------------------------------------------- 抓取

def fetch(url: str, timeout: int = 90) -> bytes:
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://docs.qq.com/smartsheet/{DOC_ID}",
        "Origin": "https://docs.qq.com",
    }
    cookie = os.environ.get("TENCENT_DOCS_COOKIE", "").strip()
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def candidate_urls() -> list[str]:
    """按优先级尝试的读取地址。"""
    urls = [
        # 智能表格主接口（需要 Cookie）
        f"https://docs.qq.com/dop-api/opendoc?id={DOC_ID}&normal=1&outformat=1&noEscape=1",
    ]
    # 逐个工作表单独取，覆盖分表结构
    for sheet in ("BB08J2", "tvoZCa", "tWVtbW"):
        urls.append(
            f"https://docs.qq.com/dop-api/opendoc?id={DOC_ID}&tab={sheet}"
            f"&normal=1&outformat=1&noEscape=1"
        )
    return urls


# ---------------------------------------------------------------- 解析

def walk(node):
    """递归遍历 JSON，找出所有 dict。"""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def _extract_field(node: dict, names: tuple[str, ...]) -> object:
    """从记录里取出指定名称的字段值（智能表格返回按字段名平铺或按 id 嵌套）。"""
    for name in names:
        if name in node:
            return node[name]
    return None


def _normalize_cell(raw: object) -> tuple[str, str]:
    """把单元格值统一成 (文字, 链接)。"""
    text, link = "", ""
    if isinstance(raw, str):
        text = raw.strip()
        link = text if text.lower().startswith("http") else ""
    elif isinstance(raw, dict):
        text = str(raw.get("text") or raw.get("title") or "").strip()
        link = str(raw.get("link") or raw.get("url") or "").strip()
    elif isinstance(raw, list):
        for item in raw:
            t, l = _normalize_cell(item)
            if l and not link:
                link = l
            if t and not text:
                text = t
    return text, link


def parse_rows(payload) -> dict[str, dict[str, str]]:
    """从接口返回里提取「编号 → {text, link, title}」。"""
    result: dict[str, dict[str, str]] = {}
    for node in walk(payload):
        title = _extract_field(node, ("标题", "title", "名称"))
        if not isinstance(title, str) or not NO_RE.search(title):
            continue
        no = NO_RE.search(title).group(1)
        raw = _extract_field(
            node, ("城通网盘链接", "城通网盘", "SSOSTVIP", "网盘", "网盘链接")
        )
        text, link = _normalize_cell(raw)
        if not text and not link:
            continue
        # 文字里含链接的，抽出真实地址
        if not link and CT_RE.search(text):
            link = CT_RE.search(text).group(0)
        # 会员专享条目只保留文字，不给链接
        if link and "SSOSTVIP" in text:
            link = ""
        if not link and not text:
            continue
        entry = {"text": text, "link": link, "title": title.strip()}
        # 同一编号出现多次时，优先保留有真实链接的
        old = result.get(no)
        if old and old.get("link") and not link:
            continue
        result[no] = entry
    return result


def parse_rows_by_regex(text: str) -> dict[str, dict[str, str]]:
    """兜底：正文里按「[编号] 标题 …… 链接」顺序就近匹配。"""
    result: dict[str, dict[str, str]] = {}
    marks = list(NO_RE.finditer(text))
    for i, m in enumerate(marks):
        no = m.group(1)
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else min(len(text), start + 900)
        chunk = text[start:end]
        title_end = chunk.find("]") if False else 0
        # 标题取编号后的一小段
        title = chunk[:80].strip()
        ct = CT_RE.search(chunk)
        vip = VIP_RE.search(chunk)
        if ct:
            result[no] = {"text": ct.group(0), "link": ct.group(0), "title": title}
        elif vip:
            result[no] = {"text": vip.group(0), "link": "", "title": title}
    return result


def fetch_rows() -> dict[str, dict[str, str]]:
    """依次尝试各地址，返回解析出的编号映射。"""
    merged: dict[str, dict[str, str]] = {}
    for url in candidate_urls():
        try:
            raw = fetch(url)
        except urllib.error.HTTPError as exc:
            print(f"  跳过 {url.split('?')[0]}…：HTTP {exc.code}")
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"  跳过 {url.split('?')[0]}…：{exc}")
            continue
        text = raw.decode("utf-8", "ignore")
        # Cookie 无效时腾讯文档会返回 200 + 空白占位 JSON，必须排除，否则会静默写空
        if re.search(r'"isBlankPage"\s*:\s*true', text) or '"isNewProject":true' in text:
            print(f"  {url.split('?')[0]}… 返回空白占位页（Cookie 未通过鉴权）")
            continue
        rows: dict[str, dict[str, str]] = {}
        try:
            rows = parse_rows(json.loads(text))
        except Exception:  # noqa: BLE001
            rows = parse_rows_by_regex(text)
        if rows:
            print(f"  {url.split('?')[0]}… 解析到 {len(rows)} 条")
            for no, row in rows.items():
                old = merged.get(no)
                if old and old.get("link") and not row.get("link"):
                    continue
                merged[no] = row
    return merged


# ---------------------------------------------------------------- 写回

def _norm_title(text: str) -> str:
    """归一化标题：去空白、标点与格式标记，OST / O.S.T 视为同一。"""
    s = re.sub(r"\s+", "", text or "")
    s = re.sub(r"[\[\(（【][^\]\)）】]*[\]\)）】]", "", s)
    s = re.sub(r"[·・.,，。、:：;；'\"\-—_]", "", s)
    return s.upper()


def _album_core(text: str) -> str:
    """取专辑主体（书名号内容优先），用于判断两张贴是否同一张专辑。"""
    s = _norm_title(text)
    m = re.search(r"《(.+?)》", s)
    if m:
        return m.group(1)
    parts = re.split(r"[（(]", s, 1)
    return parts[-1][:18] if len(parts) > 1 else s[8:26]


def title_matches(ref_title: str, doc_title: str) -> bool:
    """编号一致时再校验标题，避免张冠李戴。

    允许的差异：艺人署名不同、译名/副标题不同（如 OST ↔ O.S.T）、
    中英文写法不同（如《闪灵二人组》↔ GetBackers 这类同一作品的不同译名）。
    """
    a, b = _norm_title(ref_title), _norm_title(doc_title)
    if not a or not b:
        return True
    if a == b or a[:18] == b[:18]:
        return True
    ca, cb = _album_core(ref_title), _album_core(doc_title)
    if not ca or not cb:
        return True
    # 专辑主体一致（互为前缀 / 包含）→ 视为同一张专辑
    if ca[:10] == cb[:10] or ca[:10] in cb or cb[:10] in ca:
        return True
    # 括号内英文原名一致 → 同一作品的不同译名
    ea = re.search(r"\(([^)]{6,})\)", ref_title or "")
    eb = re.search(r"\(([^)]{6,})\)", doc_title or "")
    if ea and eb and _norm_title(ea.group(1))[:12] == _norm_title(eb.group(1))[:12]:
        return True
    return False


def apply_to_ref(albums: dict, rows: dict[str, dict[str, str]]) -> tuple[int, int, list[str]]:
    """把新抓到的网盘信息写进 tencent_ref.json 的对应编号，返回 (更新数, 标题不匹配数, 不匹配列表)。"""
    updated = 0
    mismatch: list[str] = []
    for no, row in rows.items():
        entry = albums.get(no)
        if not entry:
            continue
        doc_title = row.get("title", "")
        if doc_title and not title_matches(entry.get("title", ""), doc_title):
            mismatch.append(f"{no}: 文档「{doc_title[:40]}」≠ 快照「{entry.get('title', '')[:40]}」")
            continue
        old_drive = entry.get("drive") or {}
        drive = {"link": row.get("link", ""), "text": row.get("text", "")}
        tip_link = row.get("tipLink") or old_drive.get("tipLink") or ""
        if not drive["link"] and drive["text"].startswith("SSOSTVIP"):
            drive = {"link": "", "vip": 1}
            if tip_link:
                drive["tipLink"] = tip_link   # 保留 VIP 提示的原始超链接
        elif not drive["link"] and drive["text"]:
            drive = {"link": "", "text": drive["text"]}
            if tip_link:
                drive["tipLink"] = tip_link
        if entry.get("drive") != drive:
            entry["drive"] = drive
            updated += 1
    return updated, len(mismatch), mismatch


def apply_to_posts(posts_path: Path, ref: dict) -> int:
    """把网盘信息按编号同步到 posts.json，供弹窗渲染。"""
    if not posts_path.exists():
        return 0
    albums = ref.get("albums", {})
    try:
        payload = json.loads(posts_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0
    changed = 0
    for p in payload.get("posts", []):
        no = p.get("no")
        if not no:
            continue
        entry = albums.get(no)
        if not entry:
            continue
        drive = entry.get("drive") or {}
        if not drive:
            continue
        new_drive = {"link": drive.get("link", ""), "text": drive.get("text", "")}
        if drive.get("vip"):
            new_drive = {"link": "", "vip": 1}
            if drive.get("tipLink"):
                new_drive["tipLink"] = drive["tipLink"]
        if p.get("drive") != new_drive:
            p["drive"] = new_drive
            changed += 1
    if changed:
        posts_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return changed


def apply_to_details(details_path: Path, posts_path: Path) -> int:
    """把 posts.json 的网盘信息同步到 details.js（弹窗实际读它）。

    details.js 由 fetch_posts.py 生成，若在本脚本之后没有重新生成，
    弹窗会读到旧的空 drive。这里直接按 id 补齐 drive 字段。
    """
    if not details_path.exists() or not posts_path.exists():
        return 0
    try:
        raw = details_path.read_text(encoding="utf-8")
        prefix = "window.SSOST_DETAILS="
        if not raw.startswith(prefix):
            return 0
        payload = json.loads(raw[len(prefix):].rstrip().rstrip(";"))
        posts_payload = json.loads(posts_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0

    posts = posts_payload.get("posts", [])
    changed = 0
    for p in posts:
        pid = str(p.get("id", ""))
        if not pid or pid not in payload:
            continue
        drive = p.get("drive") or {}
        new_drive = {
            "link": str(drive.get("link") or ""),
            "text": str(drive.get("text") or ""),
        }
        if drive.get("vip"):
            new_drive = {"link": "", "vip": 1}
            if drive.get("tipLink"):
                new_drive["tipLink"] = drive["tipLink"]
        if payload[pid].get("drive") != new_drive:
            payload[pid]["drive"] = new_drive
            changed += 1
    if changed:
        details_path.write_text(
            prefix
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            + ";\n",
            encoding="utf-8",
        )
    return changed


# ---------------------------------------------------------------- 入口

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只输出当前快照统计")
    parser.add_argument(
        "--strict", action="store_true", help="拉取失败时返回非 0（排查用）"
    )
    parser.add_argument(
        "--apply-only",
        action="store_true",
        help="不在线拉取，只把 tencent_ref.json 里的网盘信息同步到 posts.json",
    )
    args = parser.parse_args()

    if not REF_PATH.exists():
        print("✗ 缺少 data/tencent_ref.json，先运行 tools/fetch_tencent_ref.py")
        return 0

    ref = json.loads(REF_PATH.read_text(encoding="utf-8"))
    albums = ref.get("albums", {})

    if args.check:
        link = len([v for v in albums.values() if (v.get("drive") or {}).get("link")])
        vip = len([v for v in albums.values() if (v.get("drive") or {}).get("vip")])
        text = len(
            [
                v
                for v in albums.values()
                if (v.get("drive") or {}).get("text")
                and not (v.get("drive") or {}).get("link")
            ]
        )
        print(f"当前快照：{len(albums)} 条编号")
        print(f"  城通链接 {link} 条 / VIP 提示 {vip} 条 / 其他文字 {text} 条")
        return 0

    if args.apply_only:
        changed = apply_to_posts(POSTS_PATH, ref)
        details_changed = apply_to_details(ROOT / "data" / "details.js", POSTS_PATH)
        print(f"✓ 已把网盘信息同步到 posts.json {changed} 条")
        print(f"✓ 已同步到 details.js（弹窗）{details_changed} 条")
        return 0

    if not os.environ.get("TENCENT_DOCS_COOKIE", "").strip():
        print("⚠ 未配置 TENCENT_DOCS_COOKIE，跳过在线刷新，保留仓库内快照")
        print("  配置方法：仓库 Settings → Secrets → Actions → 新增 TENCENT_DOCS_COOKIE")
        return 1 if args.strict else 0

    print("正在读取腾讯文档《搜搜原声SSOST》…")
    rows = fetch_rows()
    if not rows:
        print("⚠ 未获取到腾讯文档数据（Cookie 可能失效或网络受限），保留仓库内快照")
        return 1 if args.strict else 0

    updated, mismatch_count, mismatch = apply_to_ref(albums, rows)
    ref["albums"] = albums
    REF_PATH.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")

    posts_changed = apply_to_posts(POSTS_PATH, ref)
    details_changed = apply_to_details(ROOT / "data" / "details.js", POSTS_PATH)

    print(f"✓ 已更新网盘信息 {updated} 条（抓取 {len(rows)} 条编号）")
    print(f"✓ 已同步到 posts.json {posts_changed} 条")
    print(f"✓ 已同步到 details.js（弹窗）{details_changed} 条")
    if mismatch:
        print(f"⚠ 标题与快照不一致已跳过 {mismatch_count} 条：")
        for line in mismatch[:8]:
            print("   " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
