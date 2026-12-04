#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从腾讯文档《搜搜原声SSOST》智能表格抓取权威目录，用于校正站点里的艺人 / 专辑 / 格式。

文档：https://docs.qq.com/smartsheet/DQnRNc0xUY1doeE1Z
    · 原声音乐  sheet BB08J2  → 编号 00001–01000
    · 史诗音乐  sheet tvoZCa  → 编号 T0001–T0300
    · 艺人合集  sheet tWVtbW  → 艺人Artist / 字母索引

输出：data/tencent_ref.json
    {"albums": {"01030": {"title":…, "artist":…, "album":…, "format":…, "year":…}}, "artists": {…}}

依赖腾讯文档 MCP（tencent-docs 插件）。抓取失败不影响主流程，脚本返回非 0 即可忽略。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

# 优先用仓库内的 MCP 客户端副本（GitHub Actions / 无宿主环境可用），
# 回退到本机 WorkBuddy 插件目录里的原件（本地开发时用宿主注入票据）。
TOOLS_DIR = Path(__file__).resolve().parent
SCRIPT = TOOLS_DIR / "tdoc_mcp.py"
SKILL_DIR = Path(
    r"C:\Users\ASUS\.workbuddy\plugins\cache\workbuddy-builtin\tencent-docs-plugin"
    r"\5.11.3-wb.43806934.gecace0f7.ha395516167d4\skills\tencent-docs"
)
if not SCRIPT.exists():
    SCRIPT = SKILL_DIR / "tencentdocs.py"
WORKDIR = SCRIPT.parent
FILE_ID = "DQnRNc0xUY1doeE1Z"
SHEETS = [
    ("BB08J2", "原声音乐", ["标题", "日期", "格式", "类型", "城通网盘链接"]),
    ("tvoZCa", "史诗音乐", ["标题", "年份", "厂牌/艺人", "格式", "类型", "城通网盘链接"]),
    ("tWVtbW", "艺人合集", ["艺人Artist", "字母索引", "专辑Album"]),
]

NO_RE = re.compile(r"\[([^\]]{1,16})\]")


def call(sheet_id: str, fields: list[str], offset: int, limit: int = 100) -> dict:
    args = {
        "file_id": FILE_ID,
        "sheet_id": sheet_id,
        "limit": limit,
        "offset": offset,
    }
    if fields:
        args["field_titles"] = fields
    # Actions 环境用 Secret 里的 token；本地环境由宿主注入，这里不传环境变量，
    # 让子进程继承当前环境即可。
    import os

    env = os.environ.copy()
    if os.environ.get("TDOC_OAUTH_ACCESS_TOKEN"):
        # 独立 token 模式：清掉宿主痕迹，避免脚本误判为宿主托管而忽略显式 token
        env.pop("CODEBUDDY_MCP_CONFIG", None)
        env.pop("WORKBUDDY_CONFIG_DIR", None)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "tdoc_call", "tencent-docs", "smartsheet.list_records",
         json.dumps(args, ensure_ascii=False)],
        cwd=str(WORKDIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    raw = proc.stdout.strip()
    if not raw:
        raise RuntimeError(f"无输出: {proc.stderr[:300]}")
    data = json.loads(raw)
    return data.get("result", {}).get("structuredContent", {})


def cell_values(record: dict) -> dict[str, object]:
    out: dict[str, object] = {}
    for fv in record.get("field_values", []):
        name = fv.get("field", "")
        if "text_value" in fv:
            items = fv["text_value"].get("items", [])
            out[name] = " ".join(i.get("text", "") for i in items).strip()
        elif "option_value" in fv:
            items = fv["option_value"].get("items", [])
            out[name] = [i.get("text", "") for i in items]
        elif "url_value" in fv:
            items = fv["url_value"].get("items", [])
            # 同时保留显示文字与真实地址：VIP 条目显示的是提示文字
            out[name] = [
                {"text": (i.get("text") or "").strip(), "link": (i.get("link") or "").strip()}
                for i in items
            ]
    return out


def pick_drive(vals: dict[str, object]) -> dict[str, object]:
    """取城通网盘信息。

    统一形态：
      有真实地址 → {"link": 地址, "text": ""}
      会员专享   → {"vip": 1, "tipLink": 文档单元格的超链接}（文字由前端统一渲染）
    """
    for key in ("城通网盘", "城通网盘链接", "SSOSTVIP", "网盘链接"):
        raw = vals.get(key)
        if not raw:
            continue
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and item.get("link"):
                    text = item.get("text", "")
                    # VIP 提示文字：保留单元格原始超链接，前端点击可跳转
                    if "SSOSTVIP" in text:
                        out = {"link": "", "vip": 1}
                        link = item.get("link", "")
                        if link and not link.startswith("javascript:"):
                            out["tipLink"] = link
                        return out
                    if not text.lower().startswith("http"):
                        return {"link": "", "text": text}
                    return {"text": text, "link": item["link"]}
                if isinstance(item, str) and item:
                    return _drive_from_text(item)
        elif isinstance(raw, str) and raw:
            return _drive_from_text(raw)
    return {"link": "", "text": ""}


def _drive_from_text(text: str) -> dict[str, object]:
    """纯文字的网盘单元格 → 统一形态。"""
    text = text.strip()
    if not text:
        return {"link": "", "text": ""}
    if text.startswith("SSOSTVIP"):
        return {"link": "", "vip": 1}
    if text.lower().startswith("http"):
        return {"text": "", "link": text}
    return {"link": "", "text": text}


def parse_title(title: str) -> dict[str, str]:
    """ '[00003]Stelvio Cipriani《最后的后宫》L’ultimo harem(...)[FLAC]' → 编号/艺人/专辑/格式。"""
    result = {"no": "", "artist": "", "album": "", "english": "", "format": "", "year": ""}
    title = (title or "").strip()
    m = NO_RE.match(title)
    if not m:
        result["album"] = title
        return result
    result["no"] = m.group(1).strip()
    body = title[m.end():].strip()

    tail = re.search(r"\[([^\[\]]{1,24})\]\s*$", body)
    if tail:
        result["format"] = tail.group(1).strip()
        body = body[: tail.start()].strip()

    am = re.search(r"《(.+?)》", body)
    if am:
        result["album"] = am.group(1).strip()
        result["artist"] = body[: am.start()].strip(" -·:：,，")
        result["english"] = body[am.end():].strip(" -·:：,，")
    else:
        # 英文写法：'Artist – Album(Year)' 或 'Artist(编号) - Album(Year)'
        dm = re.match(r"^(.+?)\s+[–—-]\s+(.+)$", body)
        if dm:
            result["artist"] = dm.group(1).strip(" -·:：,，")
            result["album"] = dm.group(2).strip(" -·:：,，")
        else:
            result["album"] = body.strip()
    ym = re.search(r"[(（](19|20)\d{2}[)）]", body)
    if ym:
        result["year"] = ym.group(0).strip("()（）")
    return result


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    out = root / "data" / "tencent_ref.json"
    albums: dict[str, dict] = {}
    artists: dict[str, dict] = {}
    counts: dict[str, int] = {}

    for sheet_id, sheet_name, fields in SHEETS:
        offset = 0
        total = None
        while True:
            data = call(sheet_id, fields, offset)
            records = data.get("records", [])
            if total is None:
                total = data.get("total", len(records))
            for rec in records:
                vals = cell_values(rec)
                if sheet_id == "tWVtbW":
                    name = str(vals.get("艺人Artist", "")).strip()
                    if not name:
                        continue
                    artists[name] = {
                        "letter": str(vals.get("字母索引", "")).strip(),
                        "album": str(vals.get("专辑Album", "")).strip(),
                    }
                    continue
                title = str(vals.get("标题", "")).strip()
                if not title:
                    continue
                parsed = parse_title(title)
                if not parsed["no"]:
                    continue
                genre = vals.get("类型", [])
                if isinstance(genre, str):
                    genre = [genre]
                drive = pick_drive(vals)
                albums[parsed["no"]] = {
                    "title": title,
                    "artist": parsed["artist"],
                    "album": parsed["album"],
                    "english": parsed["english"],
                    "format": parsed["format"],
                    "year": parsed["year"] or str(vals.get("日期", "") or vals.get("年份", "") or ""),
                    "genre": genre,
                    "label": str(vals.get("厂牌/艺人", "")).strip(),
                    "drive": drive,
                    "sheet": sheet_name,
                }
            offset += len(records)
            if not records or len(records) < 100 or (total is not None and offset >= total):
                break
        counts[sheet_name] = offset

    # 安全阀：抓取异常（鉴权失效、接口返回空页等）时绝不能用空数据覆盖已有快照
    old_count = 0
    if out.exists():
        try:
            old_count = len(json.loads(out.read_text(encoding="utf-8")).get("albums") or {})
        except Exception:  # noqa: BLE001
            old_count = 0
    if not albums:
        print(f"✗ 抓取到 0 条专辑（旧快照 {old_count} 条），拒绝覆盖，保留现有数据", file=sys.stderr)
        return 2
    if old_count and len(albums) < old_count * 0.8:
        print(
            f"✗ 专辑数从 {old_count} 骤降到 {len(albums)}（不足 80%），疑似抓取异常，"
            f"拒绝覆盖，保留现有数据", file=sys.stderr,
        )
        return 2

    payload = {"albums": albums, "artists": artists, "counts": counts}
    # 原子写：避免中途失败留下截断的 JSON
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    print(f"已写入 {out}：专辑 {len(albums)} 条，艺人 {len(artists)} 位，明细 {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
