#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时刷新腾讯文档《搜搜原声SSOST》里的城通网盘链接（GitHub Actions 用）。

说明：
  · GitHub Actions 无法调用 WorkBuddy 的腾讯文档 MCP，这里改用公开 HTTP 接口抓取；
  · 若文档未开启「互联网可读」或网络不通，脚本会保留仓库里已有的快照并以 0 退出，
    不会让同步任务失败（快照由 `python tools/fetch_tencent_ref.py` 在本机用 MCP 刷新）。

用法：
    python tools/fetch_drive_links.py            # 尝试刷新，失败则保留快照
    python tools/fetch_drive_links.py --check    # 只看当前快照统计
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF_PATH = ROOT / "data" / "tencent_ref.json"
DOC_ID = "DQnRNc0xUY1doE1Z"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"

NO_RE = re.compile(r"\[(\d{5}|T\d{3,4})\]")
CT_RE = re.compile(r"https?://url\d+\.ctfile\.com/[^\s\"'<>\\]+")
VIP_RE = re.compile(r"SSOSTVIP[^\"'<>\\]*")


def fetch(url: str, timeout: int = 60) -> bytes:
    headers = {"User-Agent": UA, "Accept": "*/*"}
    cookie = os.environ.get("TENCENT_DOCS_COOKIE", "").strip()
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def walk(node):
    """递归遍历 JSON，找出所有 dict。"""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def parse_rows(payload) -> dict[str, dict[str, str]]:
    """从接口返回里提取 '编号 → {text, link}'。"""
    result: dict[str, dict[str, str]] = {}
    for node in walk(payload):
        title = node.get("标题") or node.get("title")
        if not isinstance(title, str) or not NO_RE.search(title):
            continue
        no = NO_RE.search(title).group(1)
        raw = (
            node.get("城通网盘链接")
            or node.get("城通网盘")
            or node.get("SSOSTVIP")
        )
        text, link = "", ""
        if isinstance(raw, dict):
            text = str(raw.get("text") or "").strip()
            link = str(raw.get("link") or "").strip()
        elif isinstance(raw, list) and raw:
            first = raw[0]
            if isinstance(first, dict):
                text = str(first.get("text") or "").strip()
                link = str(first.get("link") or "").strip()
        elif isinstance(raw, str):
            text = raw.strip()
            link = raw.strip() if raw.lower().startswith("http") else ""
        if not text and not link:
            continue
        if not link and CT_RE.search(text):
            link = CT_RE.search(text).group(0)
        if link and ("SSOSTVIP" in text or not text.lower().startswith("http")):
            link = ""  # 会员专享条目按文字展示
        result[no] = {"text": text, "link": link}
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只输出当前快照统计")
    args = parser.parse_args()

    if not REF_PATH.exists():
        print("✗ 缺少 data/tencent_ref.json，先运行 tools/fetch_tencent_ref.py")
        return 0

    ref = json.loads(REF_PATH.read_text(encoding="utf-8"))
    albums = ref.get("albums", {})

    if args.check:
        total = len([v for v in albums.values() if v.get("drive", {}).get("text")])
        link = len([v for v in albums.values() if v.get("drive", {}).get("link")])
        print(f"当前快照：{len(albums)} 条编号，网盘信息 {total} 条（链接 {link} 条）")
        return 0

    urls = [
        f"https://docs.qq.com/dop-api/opendoc?id={DOC_ID}&normal=1&outformat=1&noEscape=1",
        f"https://docs.qq.com/smartsheet/{DOC_ID}?format=json",
    ]
    rows: dict[str, dict[str, str]] = {}
    for url in urls:
        try:
            raw = fetch(url)
        except Exception as exc:  # noqa: BLE001
            print(f"  跳过 {url[:60]}…：{exc}")
            continue
        text = raw.decode("utf-8", "ignore")
        try:
            payload = json.loads(text)
            rows = parse_rows(payload)
        except Exception:  # noqa: BLE001
            # 退回正则：标题编号与相邻的 ctfile 链接
            for m in NO_RE.finditer(text):
                no = m.group(1)
                tail = text[m.end(): m.end() + 600]
                ct = CT_RE.search(tail)
                vip = VIP_RE.search(tail)
                if ct:
                    rows[no] = {"text": ct.group(0), "link": ct.group(0)}
                elif vip:
                    rows[no] = {"text": vip.group(0), "link": ""}
        if rows:
            print(f"  已从 {url[:60]}… 解析到 {len(rows)} 条")
            break

    if not rows:
        print("⚠ 未获取到腾讯文档数据（可能未开放互联网可读或网络受限），保留仓库内快照")
        return 0

    updated = 0
    for no, drive in rows.items():
        entry = albums.get(no)
        if not entry:
            continue
        if entry.get("drive") != drive:
            entry["drive"] = drive
            updated += 1
    ref["albums"] = albums
    REF_PATH.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✓ 已更新 {updated} 条网盘信息，快照共 {len(albums)} 条编号")
    return 0


if __name__ == "__main__":
    sys.exit(main())
