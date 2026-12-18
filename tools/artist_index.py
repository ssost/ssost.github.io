#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""艺人索引辅助：多艺人拆分 + 别名归并 + 首字索引字母。

索引规则（与站点一致）：
    · 拉丁字母开头 → 该字母（徐嘉良 → X）
    · 汉字开头     → 首字拼音首字母（徐嘉良 → X，谭旋 → T）
    · 韩文 / 片假名 / 数字等无法用字母识别的 → #

归并规则：
    · 繁简同名的艺人合并，保留简体写法
    · 带括号的别名统一写成「艺人名（别名）」
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

_PINYIN_TABLE: dict[str, str] = {}
_TABLE_PATH = Path(__file__).resolve().parent / "pinyin_initials.json"
if _TABLE_PATH.exists():
    try:
        _PINYIN_TABLE = json.loads(_TABLE_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        _PINYIN_TABLE = {}

_T2S_TABLE: dict[str, str] = {}
_T2S_PATH = Path(__file__).resolve().parent / "t2s_map.json"
if _T2S_PATH.exists():
    try:
        _T2S_TABLE = json.loads(_T2S_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        _T2S_TABLE = {}

# 不可见字符（零宽空格、左右标记等）
INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
# 结尾的括号别名，如 '下村阳子（Yoko Shimomura）'
ALIAS_RE = re.compile(r"\s*[（(]\s*([^（()（）]{1,48})\s*[)）]\s*$")
# 编号/型号型括号，如 'End of Silence(EOS-DB010)' 里的 EOS-DB010。
# 这类是厂牌/唱片编号标注，不是艺人别名，不能参与「带别名优先」的规范名挑选，
# 否则会把同名艺人的其他帖子一起污染成带编号的写法（T0294 事件）。
# 判定：至少含一个数字，且只由字母/数字/连字符/下划线/斜杠组成（无空格、无中日韩文字）。
CODE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_/]*$")
def is_code_alias(alias: str) -> bool:
    return bool(CODE_ALIAS_RE.match(alias or "")) and any(ch.isdigit() for ch in alias)

# 泛化艺人名 → 规范群星名称（目录艺人列显示用）
GENERIC_ARTIST_MAP = {
    "原声带": "华语群星",
    "华语原声带": "华语群星",
    "中国原声带": "华语群星",
    # Various Artists 保留原文，不改写为「华语群星」（用户要求：Various Artists 就是 Various Artists）
    # Soundtrack / Soundtracks 是泛化的「原声带」标注，统一归档到 Various Artists
    "Soundtrack": "Various Artists",
    "Soundtracks": "Various Artists",
    "群星": "华语群星",
    "韩国原声带": "韩国群星",
    "日韩原声带": "韩国群星",
    "韩国ACG": "韩国群星",
    "韩国群星（Korea Various Artists）": "韩国群星",
    "韩国群星 (Korea Various Artists)": "韩国群星",
    "日本原声带": "日本群星",
    "日本ACG": "日本群星",
    "日本群星 (Japan Various Artists)": "日本群星",
    "日本群星（日本Various Artists）": "日本群星",
}

# 人工确认安全的异写名合并：弱写法 → 规范完整写法（优先保留带别名括号的写法）。
# 仅合并同一位艺人的不同语言/空格写法，绝不合并身份标注（如「(歌手)」）或
# 被误当别名的厂牌（如 Position Music —— T0099 是 Michal 个人，T0147 才是厂牌）。
SAFE_VARIANT_MERGE: dict[str, str] = {
    "EpicMusicVn": "Epic Music VN",
    "Jawan Koo": "구자완（Jawan Koo）",
    "Kitaro": "喜多郎（Kitaro）",
    "Yoko Shimomura": "下村阳子（Yoko Shimomura）",
    "薛守哲": "장현철（薛守哲）",
    "金俊成": "김준성（金俊成）",
}


def to_simplified(text: str) -> str:
    """繁体转简体（仅映射表覆盖的汉字）。"""
    if not text:
        return ""
    return "".join(_T2S_TABLE.get(c, c) for c in text)


def split_alias(name: str) -> tuple[str, str]:
    """'下村阳子（Yoko Shimomura）' → ('下村阳子', 'Yoko Shimomura')。"""
    s = (name or "").strip()
    m = ALIAS_RE.search(s)
    if not m:
        return s, ""
    base = s[: m.start()].strip()
    alias = m.group(1).strip()
    if not base:
        return s, ""
    if is_code_alias(alias):
        return s, ""   # 编号标注不算别名，整名保留，避免污染同名艺人
    return base, alias


def canonical_artist(name: str) -> str:
    """单个艺人名的规范写法：简体 + 「（别名）」。"""
    base, alias = split_alias(name)
    simple_base = to_simplified(base)
    simple_alias = to_simplified(alias)
    if alias and simple_alias.lower() != simple_base.lower():
        return f"{simple_base}（{alias}）"
    return simple_base


def artist_group_key(name: str) -> str:
    """归并键：去掉别名后的简体名（忽略大小写）。"""
    base, _ = split_alias(name)
    return to_simplified(base).strip().lower()


def build_artist_canonical(names) -> dict[str, str]:
    """把繁简 / 带别名的同名艺人合并，保留「艺人名（别名）」写法。

    分组前先过 clean_artist_name，使泛化写法（如 Soundtrack→Various Artists）
    在归并阶段就统一；映射的 key 仍是原始写法，便于回写 posts/catalog。
    """
    cleaned: dict[str, str] = {}
    for n in names:
        if not n:
            continue
        cleaned[n] = clean_artist_name(n)
    groups: dict[str, list[str]] = {}
    for raw, c in cleaned.items():
        groups.setdefault(artist_group_key(c), []).append(raw)
    mapping: dict[str, str] = {}
    for variants in groups.values():
        with_alias = [v for v in variants if split_alias(cleaned[v])[1]]
        pick = min(with_alias, key=len) if with_alias else min(variants, key=len)
        display = canonical_artist(cleaned[pick])
        for v in variants:
            mapping[v] = display

    # 异写名二次归并：人工确认的弱写法统一指向规范完整写法。
    # value 再过一次 mapping，确保强写法本身若也被繁简归并，取到最终规范名。
    for weak, strong in SAFE_VARIANT_MERGE.items():
        if weak in mapping:
            mapping[weak] = mapping.get(strong, strong)
    return mapping


def clean_artist_name(name: str) -> str:
    """去掉前导 '#'、空白与不可见字符，并把泛化名换成规范群星名称。"""
    s = INVISIBLE_RE.sub("", (name or "").strip())
    s = s.lstrip("#").strip()
    return GENERIC_ARTIST_MAP.get(s, s)


def is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x30FF  # 日文假名
        or 0xAC00 <= cp <= 0xD7AF  # 韩文
    )


def _first_letter(text: str) -> str:
    s = clean_artist_name(text)
    if not s:
        return "#"
    ch = s[0]
    # 拉丁字母（带音标先折算）
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)
    )
    if folded.isascii() and folded.isalpha():
        return folded.upper()
    if ch in _PINYIN_TABLE:
        return _PINYIN_TABLE[ch]
    return "#"


def artist_letter(name: str) -> str:
    """艺人索引字母：中文取首字拼音首字母，纯韩文等归到 #。

    带括号别名时以别名为准：'김준성 (金俊成)' → J，'구자완 (Jawan Koo)' → J；
    别名本身无法字母识别时回退到主名（'曹英沃 (조영욱)' → S）。
    """
    base, alias = split_alias(name)
    if alias and not re.fullmatch(r"[\d\s\.\-/]+", alias):
        letter = _first_letter(alias)
        if letter != "#":
            return letter
    return _first_letter(base)


# 固定写法（乐队名本身带 &），不拆分
BAND_NAMES = {"city & vine", "city & vine production music"}


def _split_amp(chunk: str) -> list[str]:
    """按 '&' 拆分多位艺人；少数本身带 & 的乐队名保持原样。"""
    if "&" not in chunk:
        return [chunk.strip()]
    if chunk.strip().lower() in BAND_NAMES:
        return [chunk.strip()]
    parts = [p.strip() for p in re.split(r"\s*&\s*", chunk) if p.strip()]
    return parts or [chunk.strip()]


def _split_dot(chunk: str) -> list[str]:
    """按 '.' 拆分：避开 'J. Richard' 这类首字母缩写。"""
    if "." not in chunk:
        return [chunk.strip()]
    out: list[str] = []
    buf = ""
    i = 0
    while i < len(chunk):
        ch = chunk[i]
        if ch == ".":
            token = buf.rstrip().split(" ")[-1] if buf.strip() else ""
            # 单字母缩写（'J.' / 'V.'）不拆
            if len(token) == 1 and token.isalpha():
                buf += ch
                i += 1
                continue
            left = buf.strip()
            right = chunk[i + 1:]
            if left and right.strip():
                out.append(left)
                buf = right
                i = len(chunk)
                continue
        buf += ch
        i += 1
    if buf.strip():
        out.append(buf.strip())
    return [x for x in out if len(x) >= 2] or [chunk.strip()]


def split_artists(value: str) -> list[str]:
    """拆分多艺人字段：/ ; & | 、 , . 均视为分隔符（数字间的逗号除外）。"""
    if not value:
        return []
    seen: set[str] = set()
    result: list[str] = []
    # 逗号只在非数字之间断开（保护 '10,000 Watts of Iron'）
    for chunk in re.split(r"[/;；|、]|,(?!\d)|(?<!\d),", value):
        chunk = chunk.strip()
        if not chunk:
            continue
        for amp in _split_amp(chunk):
            for piece in _split_dot(amp):
                name = clean_artist_name(piece)
                if not name or len(name) < 2:
                    continue
                if name not in seen:
                    seen.add(name)
                    result.append(name)
    return result
