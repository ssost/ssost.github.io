#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从搜搜原声 Flarum 论坛抓取数据，生成静态站点的 data/posts.json。

用法：
    python tools/fetch_posts.py                 # 增量抓取新贴（默认，按发帖时间）
    python tools/fetch_posts.py --full          # 全量重抓（维护时用）
    python tools/fetch_posts.py --out path.json # 指定输出文件

GitHub Actions 每 24 小时自动运行一次。默认只抓「最新发帖」里尚未抓过的新主题，
旧主题直接复用 data/posts.json 已有数据，不再重复请求正文。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

try:  # 同目录模块：站点数据包拆分
    from site_payload import build_artist_index, write_site_files
except ImportError:  # pragma: no cover
    build_artist_index = None
    write_site_files = None

try:  # 同目录模块：艺人拆分、别名归并与索引字母
    from artist_index import (
        artist_letter,
        build_artist_canonical,
        clean_artist_name,
        split_artists,
    )
except ImportError:  # pragma: no cover
    def clean_artist_name(name: str) -> str:
        return (name or "").strip().lstrip("#").strip()

    def split_artists(value: str) -> list[str]:
        return [x.strip() for x in re.split(r"[/;；]", value or "") if x.strip()]

    def build_artist_canonical(names) -> dict[str, str]:
        return {n: n for n in names}

    def artist_letter(name: str) -> str:
        return "#"

BASE = "https://ssost.freeflarum.com"
API = BASE + "/api"
UA = "SSOST-Static-Sync/1.0 (+https://ssost.github.io)"

HEADERS = {
    "Accept": "application/vnd.api+json",
    "User-Agent": UA,
}

# 论坛发帖标签：用户指定的分组与显示名，slug 与论坛一致
TAG_GROUPS = {
    "地区": [
        ("Chinese", "华语"), ("Japanese&Korean", "日韩"), ("Europe&America", "欧美"),
        ("HongKong&Taiwan", "港台"), ("Others", "其他"),
    ],
    "音质": [
        ("Lossy", "有损"), ("Lossless", "无损"), ("hi-res", "Hi-Res"),
        ("dsd", "DSD"), ("itunes", "iTunes"),
    ],
    "题材": [
        ("Movies&TV", "影视"), ("Animation", "动画"), ("game", "游戏"),
        ("Documentary", "纪录片"), ("Stage", "舞台"), ("EPIC", "史诗"),
        ("Assorted", "精选"), ("VIP", "VIP"),
    ],
    # 合集子标签：论坛里艺人/厂牌/音效是「合集」(id17) 的子标签，作为独立筛选维度
    # 冷门标签 BegSong/Ultimate-VIP/Help 不纳入；Ultimate-VIP(至尊) 展示上归到 VIP
    "合集": [
        ("Collection", "合集"), ("Artist", "艺人"),
        ("Label", "厂牌"), ("SoundEffect", "音效"),
    ],
}


def get_json(url: str, retries: int = 4) -> dict:
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # 503/429 限流时多等一会
            last = exc
            time.sleep(1.2 * (i + 1))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.4 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


def html_to_text(content_html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", content_html or "", flags=re.I)
    text = re.sub(r"</(p|pre|code|div|li|h[1-6])>", "\n", text, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def pick(text: str, *labels: str, strict: bool = False) -> str:
    """按标签取值；strict=True 只认行首字段，避免「专辑类型：」被误当成「类型：」。"""
    for label in labels:
        m = re.search(rf"(?m)^[ \t]*{re.escape(label)}[ \t]*[：:][ \t]*([^\n]+)", text)
        if not m and not strict:
            m = re.search(rf"{re.escape(label)}\s*[：:]\s*([^\n]+)", text)
        if m:
            value = m.group(1).strip()
            if value:
                return value
    return ""


def pick_field(text: str, cn: str, en: str) -> str:
    """合集字段：中文名+英文名，有无空格都识别（艺人Artist / 艺人 Artist 等价）。
    行首匹配，避免正文里的「专辑类型：」误命中「类型 Genre」。"""
    pattern = rf"(?m)^[ \t]*{cn}\s*{en}\s*[：:][ \t]*([^\n]+)"
    m = re.search(pattern, text, re.I)
    if m:
        return m.group(1).strip()
    # 兼容只有中文名的写法（艺人：/厂牌：）
    m = re.search(rf"(?m)^[ \t]*{cn}\s*[：:][ \t]*([^\n]+)", text)
    return m.group(1).strip() if m else ""


def split_multi(value: str, seps: str = r"[/;；]") -> list[str]:
    """论坛里的多值字段以 / 或 ;（含全角；）分隔；类型字段还兼容逗号。"""
    if not value:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for part in re.split(seps, value):
        part = part.strip(" \t·:：,，")
        if part and part not in seen:
            seen.add(part)
            result.append(part)
    return result


def parse_summary(text: str) -> str:
    m = re.search(r"专辑介绍\s*[：:]\s*\n([\s\S]*?)(?:\n\s*【|\n\s*专辑曲目|\Z)", text)
    if not m:
        return ""
    lines = [x.strip() for x in m.group(1).split("\n") if x.strip()]
    return " ".join(lines)[:320]


def parse_tracks(text: str) -> str:
    """提取「专辑曲目：」或合集「目录 Catalogue：」段落，保留原始分行，剔除广告/脚本尾巴。"""
    # 兼容三种写法：新碟「专辑曲目：」、目录「曲目Track list：」、合集「目录 Catalogue」
    # 冒号可选：部分帖子写「专辑曲目」后直接换行（如 01056 天浴），没有冒号
    m = re.search(r"(?:专辑曲目|曲目\s*Track\s*list|曲目Tracklist|曲目列表|曲目)\s*[：:]?\s*\n([\s\S]*?)(?:\n\s*【|\n\s*此内容登录|\n\s*if\s*\(window|\Z)", text, re.I)
    is_catalogue = False
    if not m:
        # 合集帖：正文用「目录 Catalogue」列条目，如 1992-鲸的寓言[320KMP3]
        m = re.search(r"目录\s*Catalogue\s*[：:]?\s*\n([\s\S]*?)(?:\n\s*【|\n\s*此内容登录|\n\s*if\s*\(window|\Z)", text, re.I)
        is_catalogue = bool(m)
    if not m:
        return ""
    raw_lines = [x.strip() for x in m.group(1).split("\n")]
    MARK = "\x01"   # 内部标记分段标题行，输出前剥离

    def next_idx(i: int) -> int:
        while i < len(raw_lines):
            if raw_lines[i]:
                return i
            i += 1
        return -1

    track_re = re.compile(r"^(?:\d{1,3}\s*(?:[.、\-－]\s*)?\S|\d{4}\s*[-－—.、]\s*\S)")
    double_re = re.compile(r"^(\d{1,2})\.(\d{1,3})[.、]\s*(.+)$")
    cd_re = re.compile(r"(?i)^(CD|Disc|DISC)\s*([0-9１-９]{1,2})\b\s*$")
    cn_disc_re = re.compile(r"^[\u4e00-\u9fff]{2,12}[0-9]{1,2}$")
    reset_re = re.compile(r"^(?:0?1[.、]\s*|0?1\s+)\S")   # 下一行序号重置为 01 / 1

    def header_indices(i: int) -> list[int]:
        """返回 i 起始的独立分段标题行号（0/1/2 行）；按原贴文字保留。"""
        s = raw_lines[i]
        if track_re.match(s) or double_re.match(s):
            return []
        if is_catalogue and re.match(r"^\[[^\]]{1,12}\]\s*\S", s):
            return []
        j = next_idx(i + 1)
        if j < 0:
            return []
        if reset_re.match(raw_lines[j]):
            return [i]
        # 两行标题（中/英/任意文字均可）：第二行不是曲目，再下一行才是曲目 1
        if not track_re.match(raw_lines[j]) and not double_re.match(raw_lines[j]):
            k = next_idx(j + 1)
            if k >= 0 and reset_re.match(raw_lines[k]):
                return [i, j]
        return []

    lines: list[str] = []
    cur_disc = ""
    i = 0
    while i < len(raw_lines):
        s = raw_lines[i]
        if not s:
            i += 1
            continue

        # 分段标题按位置识别：原贴一行就一行、两行就两行，原样保留
        hdr = header_indices(i)
        if hdr:
            for k in hdr:
                lines.append(MARK + raw_lines[k])
            i = hdr[-1] + 1
            continue

        # 独立成行的 CD 1 / Disc 2：原样保留，不再强制改成 'CD 1'
        dm = cd_re.match(s)
        if dm:
            cur_disc = f"CD {dm.group(2)}"
            lines.append(MARK + s)
            i += 1
            continue

        # 双层序号 '1.01. 曲名'（CD 1 曲目 01）→ 拆成 CD 标记 + 单层曲目号
        dm = double_re.match(s)
        if dm:
            disc = f"CD {dm.group(1)}"
            if disc != cur_disc:
                cur_disc = disc
                lines.append(MARK + disc)
            lines.append(f"{dm.group(2)}. {dm.group(3)}")
            i += 1
            continue

        # 普通曲目 1. xxx；合集目录 1992-xxx / 2000-xxx（四位年份开头）
        if track_re.match(s):
            lines.append(s)
        # 合集目录条目：[编号]专辑名，如 [00345]Various Artists《冰雪奇缘...》
        elif is_catalogue and re.match(r"^\[[^\]]{1,12}\]\s*\S", s):
            lines.append(s)
        # 合集目录条目：纯文字专辑名，如 00287「Nodame Cantabile La Folle Journee Selection」
        elif is_catalogue and len(s) >= 4 and not re.search(
                r"(登录|登录后|版权|免责|http|www\.|function|hljs|window|currentScript|\{|\}|^\s*$)", s):
            lines.append(s)
        # 兜底：连续标题 / 末尾截断的「中文名+数字」，同样原样独立成行
        elif cn_disc_re.match(s):
            lines.append(MARK + s)
        elif lines and not lines[-1].startswith(MARK) and not re.search(r"(登录|登录后|版权|免责|http|www\.)", s):
            if len(s) < 120 and not s.startswith("[") and not s.startswith("{") and "function" not in s:
                lines[-1] += " " + s
        i += 1

    out: list[str] = []
    for s in lines:
        if not out or s != out[-1]:
            out.append(s)

    # 兜底：作者把下一张标题直接贴在上一首曲目末尾的情况（如「20. 曲名 春天后母心2」）
    tail_re = re.compile(r"^(.*\S)\s+([\u4e00-\u9fff]{2,10})([0-9]{1,2})\s*$")
    name_nums: dict[str, set[int]] = {}
    disc_idx: dict[str, set[int]] = {}
    for i, s in enumerate(out):
        if s.startswith(MARK):
            continue
        m = tail_re.match(s)
        if not m:
            continue
        nxt = out[i + 1] if i + 1 < len(out) else ""
        if nxt.startswith(MARK) or not reset_re.match(nxt):
            continue
        name_nums.setdefault(m.group(2), set()).add(int(m.group(3)))
        disc_idx.setdefault(m.group(2), set()).add(i)
    disc_names = {n for n, nums in name_nums.items() if len(nums) >= 2}
    if disc_names:
        idx_set = set()
        for n in disc_names:
            idx_set |= disc_idx[n]
        rebuilt: list[str] = []
        for i, s in enumerate(out):
            if s.startswith(MARK):
                rebuilt.append(s)
                continue
            m = tail_re.match(s) if i in idx_set else None
            if m and m.group(2) in disc_names:
                rebuilt.append(MARK + m.group(1).rstrip())       # 曲名去掉末尾的分段标记
                rebuilt.append(MARK + m.group(2) + m.group(3))   # 标记提成独立分段标题行
            else:
                rebuilt.append(s)
        # 最小编号为 2 时，在开头补「名称1」；已存在完整标题（含前缀）则不重复补
        plain = [x[1:] if x.startswith(MARK) else x for x in rebuilt]
        leaders: list[str] = []
        for n in disc_names:
            if min(name_nums[n]) == 2:
                leader = n + "1"
                if leader not in plain and not any(leader in x for x in plain):
                    leaders.append(MARK + leader)
        out = leaders + rebuilt
    # 瘦身：去时长括号、压空格、限制行数，控制 details.js 体积
    # CD 分段标记不计入曲目条数上限，否则多 CD 合辑会被过早截断
    MAX_TRACKS = 66
    kept: list[str] = []
    track_count = 0
    for line in out:
        is_disc = line.startswith(MARK)
        plain = line[1:] if is_disc else line
        if not is_disc:
            track_count += 1              # 始终统计真实曲目总数，用于生成「另有 N 首」提示
            if track_count > MAX_TRACKS:  # 超出上限的曲目不再渲染，但计数继续
                continue
        kept.append(plain)
    slim = []
    for line in kept:
        line = re.sub(r"[\(\[（]\s*\d{1,2}:\d{2}(?::\d{2})?\s*[\)\]）]", "", line)
        line = re.sub(r"\s{2,}", " ", line).strip()
        if line:
            slim.append(line)
    if track_count > MAX_TRACKS:
        slim.append(f"… 另有 {track_count - MAX_TRACKS} 首，前往原贴查看")
    return "\n".join(slim)


def _looks_like_artist(s: str) -> bool:
    """判断片段是否像艺人名。

    艺人名特征：短、不含逗号/斜杠等强标点。
    括号有两种情况都允许：
      · '닉앤쌔미 (Nick & Sammy)'        → 括号里是英文别名，属于艺人
      · '사랑을 말해요 (MBC 금 나와라 …)' → 括号里是节目注释，属于曲名
    判据：括号内容若明显偏长（超过 20 字），更像节目注释。
    """
    s = (s or "").strip()
    if not s or len(s) > 30:
        return False
    if re.match(r"^\d", s):
        return False
    # 含强标点的多半是曲名；但中文顿号 '、' 常用于并列艺人（严屹宽、杜若溪），需放行
    if re.search(r"[,，;；。/\\|~!！?？:：]", s):
        return False
    # 括号注释：内容过长判为曲名
    for inner in re.findall(r"[（(]([^）)]*)[）)]", s):
        if len(inner.strip()) > 20:
            return False
    return True


def _tracks_section(text: str) -> str:
    """截取「专辑曲目：」段落正文（不含标题行）。"""
    m = re.search(
        r"(?:专辑曲目|曲目\s*Track\s*list|曲目Tracklist|曲目列表|曲目)\s*[：:]?\s*\n([\s\S]*?)"
        r"(?:\n\s*【|\n\s*此内容登录|\n\s*if\s*\(window|\Z)",
        text or "", re.I,
    )
    return m.group(1) if m else ""


def parse_singers(text: str) -> list[str]:
    """从「专辑曲目」段落里提取演唱者，如 '01. Lee Ji Yong - Overture'。

    只解析曲目段正文：正文里在曲目之前常还有 [Credit] 制作名单等段落，
    那里 '曲名 – 艺人' 与 '艺人 - 曲名' 两种写法并存，混在一起会解析错乱。
    曲目段内格式统一为 '艺人 - 曲名'，取分隔符左侧即可；
    双层序号 '1.01. 艺人 - 曲名'（CD 序号 + 曲目号）同样支持。
    """
    section = _tracks_section(text)
    if not section:
        return []
    found: list[str] = []
    for line in section.split("\n"):
        # 兼容单层 '01. 曲名' 与双层 '1.01. 曲名'（CD 序号 + 曲目号）
        m = re.match(r"^\s*(?:\d{1,2}\.)?\d{1,3}[.、]\s*(.+)$", line)
        if not m:
            continue
        body = m.group(1)
        # 曲目段内格式为 '艺人 - 曲名'，取第一个分隔符左侧为艺人；
        # 曲名本身可能含连字符（'The Brothers - Second Part'），故不能取最后一个
        cands = list(re.finditer(r"\s+[-–—]\s+", body))
        if not cands:
            continue
        cm = cands[0]
        raw_name = body[: cm.start()].strip()
        # 多位并列艺人用逗号/顿号/分号分隔（'左小祖咒, 范晓萱 - 曲名'、'孙俪;黄晓明 - 曲名'），
        # 逐个拆开识别；顿号 '、' 就在 _looks_like_artist 放行名单里，这里一并拆成独立艺人。
        # 不把 '&' / '/' 当分隔符：'&' 常见于双人组合名（Daryl Hall & John Oates）；
        # '/' 若拆开会把 AC/DC 误拆成两个假艺人，留给 _looks_like_artist 的标点规则整体拒绝。
        # 注意：只拆连接号左侧的"艺人位"，曲名里的逗号（'彭飞 - 王多鱼，你兴奋起来啊！'）
        # 位于右侧，不会被误拆。
        names = [n.strip() for n in re.split(r"[,，、;；]", raw_name) if n.strip()]
        for name in names:
            # 艺人名不应含剧集/节目注释（括号里多个词或较长），也不应过长
            if not name or len(name) > 30 or not _looks_like_artist(name):
                continue
            if name not in found and len(found) < 12:
                found.append(name)
    return found


def extract_cover(content_html: str) -> str:
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', content_html or "", re.I)
    return m.group(1) if m else ""


def parse_year(value: str, title: str) -> str:
    m = re.search(r"(19|20)\d{2}", value or "")
    if m:
        return m.group(0)
    m = re.search(r"\[(19|20)\d{2}\]", title or "")
    return m.group(0) if m else ""


FORMAT_RE = re.compile(
    r"(?:FLAC|WAV|APE|DSD|DSF|DFF|MP3|M4A|AAC|AIFF|ALAC|OGG|WMA|MQA|"
    r"\d{1,3}\s*-\s*(?:44\.1|48|96|192|384)(?:\.\d)?\s*(?:FLAC|WAV))",
    re.I,
)

# 音频格式归一：统一大小写与书写（24-192FLAC → 24-192 FLAC、ape → APE、320KMP3 → 320K MP3）
CODEC_TOKENS = (
    "FLAC", "WAV", "APE", "ALAC", "AIFF", "DSF", "DSD", "DFF", "M4A", "AAC",
    "MP3", "OGG", "WMA", "MQA",
)
# 非编码但属于音频载体的补充写法
AUDIO_EXTRA = ("SACD", "DVD-Audio", "DualDisc", "UDG", "DTS-HD", "DTS")

# 带采样率的完整格式写法：24-192 FLAC / 320K MP3 / 24-96kHz FLAC
FULL_FORMAT_RE = re.compile(
    rf"^(?:\d{{1,3}}\s*-\s*\d{{1,3}}(?:\.\d)?\s*(?:[kK][hH][zZ])?\s*"
    rf"|\d{{1,3}}\s*[kK]\s*"
    rf"|(?:\d{{1,3}}\s*[kK][hH][zZ]\s*)?)"
    rf"(?:{'|'.join(CODEC_TOKENS)})(?:\s*[-+]\s*(?:{'|'.join(CODEC_TOKENS)}))*$",
    re.I,
)


def normalize_format(raw: str) -> str:
    """把格式写法统一：字母编码大写，采样率与编码之间补空格。"""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return ""
    codec_alt = "|".join(CODEC_TOKENS)
    # 24-192FLAC → 24-192 FLAC；24-96kHzFLAC → 24-96kHz FLAC
    s = re.sub(rf"(?<=\d)(?=(?:{codec_alt})\b)", " ", s, flags=re.I)
    # 320KMP3 → 320K MP3
    s = re.sub(r"(?<=[Kk])(?=(?:MP3|FLAC)\b)", " ", s)
    # 编码本身大写
    s = re.sub(
        rf"(?<![A-Za-z])({codec_alt})(?![A-Za-z])",
        lambda m: m.group(1).upper(),
        s,
        flags=re.I,
    )
    # 320k → 320K（保留 kHz）
    s = re.sub(r"(?<=\d)k(?=\s|$)", "K", s)
    return s.strip()


def is_audio_format(value: str) -> bool:
    """判断是否真正的音频格式（排除 Remastered 2016、HDtracks 这类噪音）。"""
    s = (value or "").strip()
    if not s:
        return False
    if re.search(rf"(?<![A-Za-z])(?:{'|'.join(CODEC_TOKENS)})(?![A-Za-z])", s, re.I):
        return True
    return bool(re.search(rf"(?<![A-Za-z])(?:{'|'.join(AUDIO_EXTRA)})(?![A-Za-z])", s, re.I))


def format_from_token(token: str) -> str:
    """从 '24-192 FLAC' / '320KMP3' / 'FLAC' 这类写法里取出标准格式。"""
    token = (token or "").strip()
    if not token:
        return ""
    if FULL_FORMAT_RE.match(token):
        return normalize_format(token)
    f = FORMAT_RE.search(token)
    return normalize_format(f.group(0)) if f else ""


# 非编码但常见的音频载体写法
FORMAT_EXTRA_TOKENS = (
    "DTS-ES", "DTS-HD", "DTS", "DVD-Audio", "DualDisc", "SACD", "ISO", "UMD",
    "VCD", "UPDTS", "MQA", "HDCD", "REMUX",
)
_RATE_PART = (
    r"(?:(?:\d{1,3}\s*-\s*)*\d{1,3}(?:\.\d)?(?:\s*[kK][hH][zZ])?|\d{1,3}\s*[kK])"
)
FORMAT_TOKEN_RE = re.compile(
    rf"(?:{_RATE_PART}\s*)?(?:{'|'.join(CODEC_TOKENS)})"
    rf"|(?:{'|'.join(FORMAT_EXTRA_TOKENS)})",
    re.I,
)


def split_formats(value: str) -> tuple[list[str], bool]:
    """把复合格式拆成单个格式：'SACD-ISO+DSF' → ['SACD','ISO','DSF']。

    第二个返回值表示是否每一段都被完整识别（用于决定展示时是否改写为拆分形式）。
    """
    s = normalize_format(value)
    if not s:
        return [], False
    bare_re = re.compile(
        rf"^(?:{'|'.join(CODEC_TOKENS)}|{'|'.join(FORMAT_EXTRA_TOKENS)})$", re.I
    )
    tokens: list[str] = []
    clean = True
    for chunk in [c.strip() for c in re.split(r"\s*[+,/]\s*", s) if c.strip()]:
        # '-' 分隔：两侧都是裸格式才拆（避免拆坏 24-192 FLAC）
        parts = [p for p in re.split(r"\s*-\s*", chunk) if p.strip()]
        if len(parts) > 1 and all(bare_re.match(p.strip()) for p in parts):
            for p in parts:
                p = normalize_format(p)
                if p and p not in tokens:
                    tokens.append(p)
            continue
        if FULL_FORMAT_RE.match(chunk) or bare_re.match(chunk):
            token = normalize_format(chunk)
            if token and token not in tokens:
                tokens.append(token)
            continue
        found = [m.group(0).strip() for m in FORMAT_TOKEN_RE.finditer(chunk)]
        found = [f for f in found if f]
        if len(found) == 1:
            token = normalize_format(found[0])
            if token and token not in tokens:
                tokens.append(token)
            # 未完整覆盖整段时保留原写法（如 '磁带转WAV'、'FLAC分轨'）
            strip = lambda x: re.sub(r"[\s\-+]+", "", x).lower()
            if strip(found[0]) != strip(chunk):
                clean = False
        else:
            # 无法可靠拆分，整段保留
            clean = False
            if chunk not in tokens:
                tokens.append(chunk)
    return tokens, clean


def parse_full_title(text: str, fallback: str) -> str:
    """正文首行通常是完整专辑标题，如 '[01030]王蔚《出走人生电台》[FLAC]'。"""
    for line in (text or "").split("\n")[:6]:
        line = line.strip()
        if not line:
            continue
        if re.match(r"^\[[^\]]{1,16}\]", line) and (
            "《" in line or FORMAT_RE.search(line) or re.search(r"\[(19|20)\d{2}\]", line)
        ):
            return line[:200]
    return fallback


def parse_artist_from_full_title(full_title: str, fallback: str = "") -> str:
    """从 '[01030]王蔚《出走人生电台 网络电影原声带》[FLAC]' 提取 '王蔚'。"""
    title = full_title or ""
    # 中文/常规格式：编号]艺人《专辑》
    m = re.search(r"^\[[^\]]{1,16}\]\s*(.+?)\s*《", title)
    if not m:
        # 英文格式：编号]Artist – Album(Year)
        m = re.match(r"^\[[^\]]{1,16}\]\s*(.+?)\s+[–—]\s+", title)
    if m:
        artist = m.group(1).strip(" -·:：,，、")
        if artist and len(artist) <= 80:
            return artist
    return fallback


def parse_post_fields(text: str, title: str) -> dict:
    """统一解析帖子正文的元数据字段，艺人严格取「艺人Artist：/艺人：」。"""
    full_title = parse_full_title(text, title)
    # 艺人优先取正文字段，多位以 / ; & | 、 . 区分；没有字段时才退回完整标题
    # pick_field 对「艺人Artist / 艺人 Artist / 艺人：」有无空格都识别
    artist_raw = pick_field(text, "艺人", "Artist") or pick(text, "艺人Artist", "艺人")
    artists = split_artists(artist_raw)
    artist_source = "field"
    if not artists:
        fallback_artist = parse_artist_from_full_title(full_title, "")
        artists = split_artists(fallback_artist)
        artist_source = "title"
    # 类型只认「类型Genre / 类型」行，专辑风格单独存放，不混进类型
    genre_raw = pick_field(text, "类型", "Genre") or pick(text, "类型Genre", "类型", strict=True)
    style_raw = pick(text, "专辑风格", "风格", strict=True)
    # 厂牌/音效：厂牌兼容品牌/唱片公司等多种中文写法；音效取「音效 Sound Effect」
    label_raw = (pick_field(text, "厂牌", "Label") or pick_field(text, "品牌", "Label")
                 or pick(text, "唱片公司", "发行公司", "出版公司"))
    # 厂牌多值拆分：按 & / ; 拆（不再拆逗号——英文名里的 Co., Ltd. 会被误拆成两家）
    # & 多为公司名的一部分（CJ E&M、Music&New、A&M 等），不当作厂牌分隔符，
    # 否则 CJ E&M 会被拆成 ['CJ E','M']。真多厂牌仍用 / ; ； 分隔。
    label_list = split_multi(label_raw, r"[/;；]")
    sound_raw = pick_field(text, "音效", r"Sound\s*Effect")
    # 合集帖简介上方的展示字段：地区 / 代表，与艺人/译名/类型同样有无空格都识别
    region_raw = pick_field(text, "地区", "Region") or pick(text, "地区Region", "地区")
    representative_raw = pick_field(text, "代表", "Representative") or pick(text, "代表Representative", "代表")
    return {
        "fullTitle": full_title,
        "artist": artists[0] if artists else "",
        "artists": artists,
        "artistSource": artist_source,
        "translation": pick_field(text, "译名", "Translation") or pick(text, "译名 Translation", "译名Translation", "译名", "英文名", "English Name"),
        "region": region_raw,
        "representative": representative_raw,
        "composer": pick(text, "作曲Composer", "作曲"),
        "label": label_raw,
        "labels": label_list,
        "soundEffect": sound_raw,
        "albumId": pick(text, "编号ID", "编号"),
        "genre": genre_raw,
        "genres": split_multi(genre_raw, r"[/;；,，]"),
        "style": style_raw,
        "publisher": pick(text, "出版Publisher", "出版"),
        "release": pick(text, "发布Release", "发行时间", "发行日期"),
        "language": pick(text, "语种", "语言"),
        "category": pick(text, "专辑类别", "专辑类型"),
        "format": parse_format(text, full_title, title),
    }


def parse_format(text: str, full_title: str, fallback_title: str = "") -> str:
    """优先取正文的「格式Format：」，其次完整标题末尾方括号内的音频格式。"""
    m = re.search(r"格式(?:\s*Format)?\s*[：:]\s*([^\n\r]{1,40})", text or "", re.I)
    if m:
        value = format_from_token(m.group(1))
        if value:
            return value
    for title in (full_title, fallback_title):
        tail = re.search(r"\[([^\[\]]{1,24})\]\s*$", title or "")
        if tail:
            token = tail.group(1)
            if re.fullmatch(r"(19|20)\d{2}", token):
                continue
            value = format_from_token(token)
            if value:
                return value
    return ""


def fetch_post(post_id: str) -> dict:
    url = f"{API}/posts/{post_id}"
    data = get_json(url)["data"]
    attrs = data.get("attributes", {})
    content = attrs.get("contentHtml", "")
    return {
        "contentHtml": content,
        "text": html_to_text(content),
        "createdAt": attrs.get("createdAt", ""),
    }


def post_number(title: str) -> str:
    """'[01030]xxx' → '01030'。"""
    m = re.match(r"^\[([^\]]{1,16})\]", (title or "").strip())
    return m.group(1).strip() if m else ""


def clean_english(value: str) -> str:
    """去掉尾部非格式的方括号备注，如 '[Remastered 2016]'。"""
    s = value or ""
    while True:
        m = re.search(r"\[([^\[\]]{1,24})\]\s*$", s)
        if not m or is_audio_format(m.group(1)):
            break
        s = s[: m.start()].strip()
    return s


def resolve_format(body_fmt: str, ref_fmt: str = "", title_fmt: str = "") -> str:
    """格式只认真正的音频格式：腾讯文档 → 正文 → 标题，并统一大小写书写。"""
    for cand in (ref_fmt, body_fmt, title_fmt):
        value = normalize_format(cand)
        if is_audio_format(value):
            return value
    return ""


def strip_catalog_code(name: str) -> str:
    """去掉艺人名尾部的唱片编号，如 'Amadea Premium(AMPP003)' → 'Amadea Premium'。"""
    s = (name or "").strip()
    m = re.search(r"\s*[(（]([A-Za-z0-9]{2,12})[)）]$", s)
    if m:
        s = s[: m.start()].strip()
    return s


def load_tencent_ref(root: Path) -> dict:
    """腾讯文档《搜搜原声SSOST》智能表格的权威目录，用于校正艺人与格式。"""
    path = root / "data" / "tencent_ref.json"
    if not path.exists():
        return {"albums": {}, "artists": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"albums": {}, "artists": {}}
    albums = data.get("albums") or {}
    for entry in albums.values():
        if entry.get("artist"):
            entry["artist"] = strip_catalog_code(clean_artist_name(entry["artist"]))
    return {"albums": albums, "artists": data.get("artists") or {}}


def normalize_drive(drive: dict) -> dict:
    """统一城通网盘字段形态。

    有真实地址 → {link, text}
    会员专享   → {vip: 1, tipLink?}（文字由前端统一渲染，tipLink 为文档单元格原链接）
    """
    drive = drive or {}
    if not isinstance(drive, dict):
        return {}
    link = str(drive.get("link") or "").strip()
    text = str(drive.get("text") or "").strip()
    if link:
        return {"link": link, "text": ""}
    if drive.get("vip") or text.startswith("SSOSTVIP"):
        out = {"vip": 1, "link": ""}
        tip = str(drive.get("tipLink") or drive.get("hint") or "").strip()
        if tip and not tip.startswith("javascript:"):
            out["tipLink"] = tip
        return out
    if text:
        return {"link": "", "text": text}
    return {}


def build_post(disc: dict, post: dict, tag_names: dict[str, str], ref: dict | None = None) -> dict:
    attrs = disc.get("attributes", {})
    title = attrs.get("title", "").strip()
    text = post["text"]
    fields = parse_post_fields(text, title)

    ref_entry = ((ref or {}).get("albums") or {}).get(post_number(title), {})

    # 艺人：正文「艺人Artist/艺人」优先，其次腾讯文档，最后才用标题推断
    artist = fields["artist"]
    artists = list(fields["artists"])
    if fields["artistSource"] != "field" and ref_entry.get("artist"):
        artist = ref_entry["artist"]
        artists = [ref_entry["artist"]]

    fmt = resolve_format(fields["format"], ref_entry.get("format", ""))

    # 腾讯文档里的城通网盘（会员专享条目只显示提示文字）
    drive = ref_entry.get("drive") or {}
    if not isinstance(drive, dict):
        drive = {}

    genres = list(fields["genres"])
    if not genres:
        genres = [g for g in (ref_entry.get("genre") or []) if g]

    tag_ids = [t["id"] for t in disc.get("relationships", {}).get("tags", {}).get("data", [])]
    tags = [tag_names[t] for t in tag_ids if t in tag_names]

    singers = parse_singers(text)

    return {
        "id": disc.get("id", ""),
        "firstPostId": str(
            (disc.get("relationships", {}).get("firstPost", {}).get("data") or {}).get("id", "")
        ),
        "no": post_number(title),
        "title": title,
        "fullTitle": fields["fullTitle"],
        "format": fmt,
        "url": f"{BASE}/d/{disc.get('id', '')}-{attrs.get('slug', '')}",
        "artist": artist,
        "artists": artists,
        "singers": singers,
        "translation": fields["translation"],
        "region": fields["region"],
        "representative": fields["representative"],
        "soundEffect": fields["soundEffect"],
        "composer": fields["composer"],
        "label": fields["label"],
        "labels": fields["labels"],
        "albumId": fields["albumId"],
        "genre": fields["genre"],
        "genres": genres,
        "style": fields["style"],
        "publisher": fields["publisher"],
        "release": fields["release"],
        "drive": normalize_drive(drive),
        "year": parse_year(fields["release"], title) or ref_entry.get("year", ""),
        "language": fields["language"],
        "category": fields["category"],
        "cover": "",
        "coverSource": extract_cover(post["contentHtml"]),
        "summary": parse_summary(text),
        "tracks": parse_tracks(text),
        "tags": tags,
        "createdAt": attrs.get("createdAt", ""),
        "lastPostedAt": attrs.get("lastPostedAt", ""),
    }


def load_url_cache(path: Path) -> dict[str, str]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return {}


def parse_catalog_title(item: dict, title: str) -> None:
    """从论坛编号帖标题补全字段；兼容 '[01027]爱情CEO 网络剧原声带[2018]' 与 '[00551]艺人《专辑》[FLAC]'。"""
    body = re.sub(r"^\[[^\]]{1,16}\]\s*", "", title)
    tail = re.search(r"\[([^\[\]]{1,24})\]\s*$", body)
    fmt, year = "", ""
    if tail:
        token = tail.group(1)
        if re.fullmatch(r"(19|20)\d{2}", token):
            year = token
        elif not re.fullmatch(r"\d{2}-[\d.]+\s*\w+", token):
            fmt = token
        body = body[:tail.start()].strip()

    am = re.search(r"《(.+?)》", body)
    if am:
        album = am.group(1)
        artist = body[:am.start()].strip(" -·:：")
        english = body[am.end():].strip(" -·:：")
    else:
        # 论坛编号帖通常无艺人，如 "[01027]爱情CEO 网络剧原声带[2018]"
        album, artist, english = body.strip(), "", ""
    if not item.get("artist"):
        names = split_artists(artist)
        if names:
            item["artist"] = names[0]
            item["artists"] = names
    if not item.get("album"):
        item["album"] = album
    if not item.get("english"):
        item["english"] = english
    if not item.get("format"):
        item["format"] = fmt
    if not item.get("year"):
        ym = re.search(r"\((19|20)\d{2}\)", body)
        item["year"] = year or parse_year("", title) or (ym.group(0).strip("()") if ym else "")


def catalog_sort_key(x: dict) -> tuple:
    """目录排序：编号倒序 01030 → 00001，随后 T0300 → T0001，其他置后。"""
    no = str(x.get("no", ""))
    if re.fullmatch(r"\d{5}", no):
        return (0, -int(no), "")
    if re.fullmatch(r"T\d+", no, re.I):
        return (1, -int(re.sub(r"\D", "", no)), "")
    return (2, 0, no)


def _fill_tag_names(page: dict, tag_names: dict[str, str]) -> None:
    """从列表接口的 included 中收集 slug → 显示名映射。"""
    for inc in page.get("included", []):
        if inc.get("type") == "tags":
            tag_names[inc["id"]] = inc.get("attributes", {}).get("slug", inc["id"])


def _ensure_tag_names(tag_names: dict[str, str]) -> None:
    """included 没带标签时，单独请求标签接口兜底。"""
    if tag_names:
        return
    try:
        tag_page = get_json(f"{API}/tags")
        for t in tag_page.get("data", []):
            tag_names[t["id"]] = t.get("attributes", {}).get("slug", t["id"])
    except Exception:  # noqa: BLE001
        pass


def fetch_all_discussions() -> tuple[list[dict], dict[str, str]]:
    """全量抓取主题列表（--full 维护模式，按发帖时间倒序）。"""
    all_discussions: list[dict] = []
    tag_names: dict[str, str] = {}
    offset = 0
    page_size = 50
    while True:
        page = get_json(
            f"{API}/discussions?page%5Blimit%5D={page_size}"
            f"&page%5Boffset%5D={offset}&sort=-createdAt"
        )
        batch = page.get("data", [])
        _fill_tag_names(page, tag_names)
        all_discussions.extend(batch)
        print(f"  主题列表 {offset + len(batch)} / {page['meta']['page'].get('total', '?')}", flush=True)
        if len(batch) < page_size:
            break
        offset += page_size
        if offset > 5000:  # 安全阀
            break
    _ensure_tag_names(tag_names)
    return all_discussions, tag_names


def fetch_new_discussions(
    known_ids: set[str], page_size: int = 50, max_pages: int = 40
) -> tuple[list[dict], dict[str, str], int]:
    """按「最新发帖」只抓新增主题；遇到整页都是已抓过的主题就停止。

    对应论坛页面的 ?sort=newest（API 参数 sort=-createdAt，按发帖时间而非最后回复时间）。
    返回 (新主题列表, 标签映射, 扫描过的主题数)。
    """
    fresh: list[dict] = []
    tag_names: dict[str, str] = {}
    offset = 0
    scanned = 0
    for _ in range(max_pages):
        page = get_json(
            f"{API}/discussions?page%5Blimit%5D={page_size}"
            f"&page%5Boffset%5D={offset}&sort=-createdAt"
        )
        batch = page.get("data", [])
        _fill_tag_names(page, tag_names)
        scanned += len(batch)
        newly = [d for d in batch if str(d.get("id", "")) not in known_ids]
        fresh.extend(newly)
        total = page["meta"]["page"].get("total", "?")
        print(f"  最新发帖扫描 {scanned} / {total}，新增 {len(fresh)}", flush=True)
        if len(batch) < page_size or not newly:
            break
        offset += page_size
    _ensure_tag_names(tag_names)
    return fresh, tag_names, scanned


def build_catalog_from_discussions(discussions: list[dict], tag_names: dict[str, str]) -> list[dict]:
    """全站主题 → 目录条目，编号支持 5 位数字与 T 编号，地址为真实主题链接。"""
    items: list[dict] = []
    seen_ids: set[str] = set()
    for d in discussions:
        did = str(d.get("id", ""))
        if did in seen_ids:
            continue
        seen_ids.add(did)
        attrs = d.get("attributes", {})
        title = attrs.get("title", "").strip()
        m = re.match(r"^\[([^\]]{1,16})\]\s*(.*)$", title)
        no = m.group(1) if m else f"D{did}"
        first_post = d.get("relationships", {}).get("firstPost", {}).get("data") or {}
        item = {
            "no": no,
            "artist": "", "artists": [], "album": "", "english": "",
            "format": "", "year": "", "url": f"{BASE}/d/{did}",
            "title": title, "fromForum": True,
            "discussionId": did, "firstPostId": str(first_post.get("id", "")),
        }
        if m:
            # 标题里若含 24-192 这类格式 token，parse_catalog_title 会误当格式，先保护
            safe_title = re.sub(r"\[\d{2}-\d+(?:\.\d+)?\s*\w+\]", "", title)
            parse_catalog_title(item, safe_title)
            if not item["format"] and FORMAT_RE.search(title):
                item["format"] = FORMAT_RE.search(title).group(0)
            # 标题推断出来的值只作兜底，最终以正文 / 腾讯文档为准
            item["titleArtist"] = item.get("artist", "")
            item["titleFormat"] = item.get("format", "")
            item["artist"] = ""
            item["artists"] = []
            item["format"] = ""
        else:
            item["album"] = title
            item["titleArtist"] = ""
            item["titleFormat"] = ""
        ids = [t["id"] for t in d.get("relationships", {}).get("tags", {}).get("data", [])]
        item["tags"] = [tag_names[i] for i in ids if i in tag_names]
        items.append(item)

    items.sort(key=catalog_sort_key)
    return items


def parse_catalog_meta(text: str, title: str) -> dict[str, str]:
    """从帖子正文解析目录所需的艺人 / 格式，艺人以「艺人Artist：/艺人：」为准。"""
    fields = parse_post_fields(text, title)
    return {
        "fullTitle": fields["fullTitle"],
        "artist": fields["artist"],
        "artists": fields["artists"],
        "format": fields["format"],
    }


def enrich_catalog_from_posts(
    catalog: list[dict], posts: list[dict], cache_path: Path,
    ref: dict | None = None, workers: int = 8,
) -> int:
    """用主题正文首行 + 腾讯文档权威目录补全目录的艺人与格式；结果缓存，避免每天重复请求。"""
    cache = load_url_cache(cache_path)
    ref_albums = ((ref or {}).get("albums") or {})

    # 已抓正文的主题直接进入缓存；键必须是 firstPostId（与下方查询一致），
    # 旧数据没有该字段时回退用 id，兼容历史快照
    for p in posts:
        key = p.get("firstPostId") or p.get("id", "")
        cache["post:" + str(key)] = {
            "fullTitle": p.get("fullTitle", ""),
            "artist": p.get("artist", ""),
            "artists": p.get("artists", []),
            "format": p.get("format", ""),
            "style": p.get("style", ""),
            "genres": p.get("genres", []),
        }

    pending: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in catalog:
        pid = str(item.get("firstPostId", ""))
        if not pid or pid in seen or "post:" + pid in cache:
            continue
        seen.add(pid)
        pending.append((pid, item.get("title", "") or item.get("album", "")))

    if pending:
        print(f"正在补全目录艺人与格式（需解析 {len(pending)} 篇正文首行）…", flush=True)
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(fetch_post, pid): (pid, title) for pid, title in pending
            }
            for future in as_completed(futures):
                pid, title = futures[future]
                try:
                    cache["post:" + pid] = parse_catalog_meta(future.result()["text"], title)
                except Exception:  # noqa: BLE001
                    pass
                done += 1
                if done % 100 == 0:
                    cache_path.write_text(
                        json.dumps(cache, ensure_ascii=False), encoding="utf-8"
                    )
                    print(f"  已解析 {done}/{len(pending)} 篇…", flush=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

    filled = 0
    for item in catalog:
        meta = cache.get("post:" + str(item.get("firstPostId", ""))) or {}
        ref_entry = ref_albums.get(item["no"], {}) or {}
        if meta.get("fullTitle"):
            item["fullTitle"] = meta["fullTitle"]

        # 艺人：腾讯文档权威值 → 正文「艺人Artist」→ 标题推断
        names = split_artists(ref_entry.get("artist", ""))
        if not names:
            for raw in (meta.get("artist", ""), item.get("titleArtist", "")):
                names = split_artists(raw)
                if names:
                    break
        if not names:
            for raw in (meta.get("artists") or []):
                names = split_artists(raw)
                if names:
                    break
        if names:
            item["artist"] = names[0]
            item["artists"] = names
            filled += 1

        # 格式：只认真正的音频格式，正文 → 腾讯文档 → 标题兜底
        item["format"] = resolve_format(
            meta.get("format", ""), ref_entry.get("format", ""), item.get("titleFormat", "")
        )
        # 复合格式拆分成单个格式，便于按 SACD / ISO / DSF 分别检索
        tokens, clean = split_formats(item["format"])
        item["formats"] = tokens or ([item["format"]] if item["format"] else [])
        item["formatText"] = " / ".join(tokens) if (clean and len(tokens) > 1) else item["format"]

        # 专辑名：腾讯文档带《》时更干净，优先采用
        if ref_entry.get("artist") and ref_entry.get("album"):
            item["album"] = ref_entry["album"]
            item["english"] = clean_english(ref_entry.get("english", ""))

        if not item.get("year") and ref_entry.get("year"):
            item["year"] = ref_entry["year"]
        if ref_entry.get("genre"):
            item["genres"] = ref_entry["genre"]
    print(f"目录补全完成：艺人 {filled} 条", flush=True)
    return filled


# 图床直链白名单：这些站点封面无防盗链、带长缓存，不下载不入库，
# 只把地址规整成卡片所需的缩略尺寸（网易云补 param=240y240，QQ 音乐换 R300x300），
# 避免首屏直接下载几 MB 原图，也不占仓库体积。
NETEASE_COVER_PARAM = "param=240y240"
QQ_COVER_SIZE = "300x300"


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def direct_cover_url(url: str) -> str:
    """白名单图床的封面返回规整后的直链地址；其余情况返回空字符串。"""
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return ""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if _host_matches(host, "music.126.net"):
        # 统一成缩略尺寸：原帖自带的 ?param=800y800 也要替换成 240y240，
        # 否则新帖会原样加载几百 KB 的大图；没有 param 就补上。
        if re.search(r"[?&]param=", url, re.I):
            return re.sub(
                r"([?&])param=[^&#]*",
                lambda m: m.group(1) + NETEASE_COVER_PARAM,
                url,
                count=1,
                flags=re.I,
            )
        return url + ("&" if "?" in url else "?") + NETEASE_COVER_PARAM
    if _host_matches(host, "gtimg.cn"):
        # 仅规整 QQ 音乐专辑封面路径：/music/photo_new/T002R800x800M...
        return re.sub(
            r"(/music/photo_new/T002R)\d+x\d+(M)",
            rf"\g<1>{QQ_COVER_SIZE}\g<2>",
            url,
            count=1,
        )
    return ""


def download_covers(posts: list[dict], cover_dir: Path, workers: int = 6, limit: int = 0) -> int:
    """把封面保存到本地，避免图片站点防盗链导致 GitHub Pages 上封面不显示。

    网易云 / QQ 音乐走直链白名单，不下载不压缩，只把缩略尺寸规整为 240 / 300。
    limit 为 0 表示不限；已存在的封面直接复用，不计入下载量。
    """
    cover_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    lock = threading.Lock()

    def one(post: dict) -> None:
        nonlocal saved
        url = post.get("coverSource", "")
        if not url.startswith("http"):
            return
        # 网易云 / QQ 音乐：白名单直链，不下载不压缩；只规整缩略尺寸参数。
        # 放在本地文件复用判断之前，让已有本地封面的老帖下次也能切回直链。
        direct = direct_cover_url(url)
        if direct:
            post["cover"] = direct
            return
        dest = cover_dir / f"{post['id']}.jpg"
        if dest.exists() and dest.stat().st_size > 1000:
            post["cover"] = f"assets/covers/{dest.name}"
            return
        with lock:
            if limit and saved >= limit:
                return
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Referer": BASE}
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = resp.read(15_000_000)
            if len(data) < 1000:
                return
            # 用 Pillow 统一压缩为网页预览尺寸；解析失败说明文件损坏，直接丢弃
            try:
                from PIL import Image
                import io

                with Image.open(io.BytesIO(data)) as im:
                    rgb = im.convert("RGB")
                    # 列表卡片约222px、弹窗约290px，240px 足够清晰且体积减半
                    rgb.thumbnail((240, 240))
                    buf = io.BytesIO()
                    rgb.save(buf, "JPEG", quality=80, optimize=True, progressive=True)
                    dest.write_bytes(buf.getvalue())
            except Exception:  # noqa: BLE001
                if dest.exists():
                    dest.unlink()
                return
            post["cover"] = f"assets/covers/{dest.name}"
            with lock:
                saved += 1
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, posts))
    return saved


def download_site_logo(root: Path) -> None:
    """把论坛 LOGO 保存到本地，避免外链在 Pages 上加载失败。"""
    dest = root / "assets" / "logo.png"
    if dest.exists() and dest.stat().st_size > 500:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        req = urllib.request.Request(
            f"{BASE}/assets/favicon-gwkykgto.png", headers={"User-Agent": UA}
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read(500_000)
        if len(data) > 500:
            dest.write_bytes(data)
            print(f"已保存站点 LOGO 到 {dest}")
    except Exception as exc:  # noqa: BLE001
        print(f"  站点 LOGO 下载失败（保留现有图标）: {exc}")


def build_artist_letters(posts: list[dict], catalog: list[dict]) -> dict[str, str]:
    """艺人 → 索引字母：中文取首字拼音首字母，纯韩文等归到 #。"""
    names: set[str] = set()
    for p in posts:
        for a in p.get("artists") or []:
            names.add(a)
    for c in catalog:
        for a in c.get("artists") or []:
            names.add(a)
        if c.get("artist"):
            names.add(c["artist"])
    return {n: artist_letter(n) for n in sorted(names) if n}


def apply_artist_canonical(posts: list[dict], catalog: list[dict]) -> dict[str, str]:
    """繁简 / 带别名的同名艺人合并为一条，保留「艺人名（别名）」写法。"""
    raws: set[str] = set()
    for p in posts:
        raws.update(p.get("artists") or [])
    for c in catalog:
        raws.update(c.get("artists") or [])
    if not raws:
        return {}
    mapping = build_artist_canonical(raws)
    merged = 0
    for p in posts:
        arts: list[str] = []
        for a in p.get("artists") or []:
            ca = mapping.get(a, a)
            if ca not in arts:
                arts.append(ca)
        if arts and p.get("artist") and p["artist"] != arts[0]:
            merged += 1
        p["artists"] = arts
        p["artist"] = arts[0] if arts else p.get("artist", "")
    for c in catalog:
        arts = []
        for a in c.get("artists") or []:
            ca = mapping.get(a, a)
            if ca not in arts:
                arts.append(ca)
        c["artists"] = arts
        if arts:
            c["artist"] = arts[0]
    print(f"艺人别名归并：{len(mapping)} 个写法 → {len(set(mapping.values()))} 位艺人", flush=True)
    return mapping


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="读取正文的主题数上限（0 表示不限；仅 --full 时有效）")
    parser.add_argument("--cover-limit", type=int, default=500, help="最多下载多少张封面（控制仓库体积）")
    parser.add_argument("--out", type=str, default="", help="输出 JSON 路径")
    parser.add_argument("--no-covers", action="store_true", help="不下载封面到本地")
    parser.add_argument("--full", action="store_true", help="全量重抓所有主题（默认只增量抓新贴）")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    out = Path(args.out) if args.out else root / "data" / "posts.json"
    out.parent.mkdir(parents=True, exist_ok=True)

    download_site_logo(root)

    ref = load_tencent_ref(root)
    if ref.get("albums"):
        print(f"已载入腾讯文档权威目录 {len(ref['albums'])} 条，用于校正艺人与格式")

    # 增量模式：已有 posts.json 时只抓新贴，旧贴正文不再重复请求
    old_posts: list[dict] = []
    old_catalog: list[dict] = []
    existing_meta: dict = {}
    if out.exists() and not args.full:
        try:
            existing = json.loads(out.read_text(encoding="utf-8"))
            old_posts = existing.get("posts") or []
            old_catalog = existing.get("catalog") or []
            existing_meta = existing.get("meta") or {}
            # 旧快照的 posts 没有 firstPostId，用目录里的映射回填，
            # 让缓存键从第一次运行起就统一用 firstPostId（避免重复抓正文）
            fp_by_disc = {
                str(i.get("discussionId")): str(i.get("firstPostId", ""))
                for i in old_catalog if i.get("discussionId") and i.get("firstPostId")
            }
            for p in old_posts:
                if not p.get("firstPostId"):
                    p["firstPostId"] = fp_by_disc.get(str(p.get("id", "")), "")
        except Exception as exc:  # noqa: BLE001
            print(f"旧数据读取失败，改为全量抓取：{exc}")

    # 曲目功能上线前的旧快照只有 summary、没有 tracks；增量模式会原样复用旧贴，
    # 导致只有新贴有曲目。这里按 firstPostId 回补正文曲目，补完后字段即存在，后续不再重复抓。
    if old_posts and not args.full:
        missing = [p for p in old_posts if p.get("firstPostId") and "tracks" not in p]
        if missing:
            print(f"检测到 {len(missing)} 篇旧贴缺少 tracks，正在回补曲目…", flush=True)
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {
                    pool.submit(fetch_post, str(p["firstPostId"])): p
                    for p in missing
                }
                for future in as_completed(futures):
                    p = futures[future]
                    try:
                        p["tracks"] = parse_tracks(future.result().get("text", ""))
                    except Exception as exc:  # noqa: BLE001
                        print(f"  回补 {p.get('id')} 失败: {exc}")
            print("旧贴曲目回补完成", flush=True)

    if old_posts:
        known_ids = {str(p.get("id", "")) for p in old_posts}
        known_ids.update(
            str(i["discussionId"]) for i in old_catalog if i.get("discussionId")
        )
        print(f"已有 {len(old_posts)} 篇正文，按最新发帖增量抓取新贴…", flush=True)
        discussions, tag_names, scanned = fetch_new_discussions(known_ids)
        if args.limit > 0:
            discussions = discussions[: args.limit]
    else:
        print("正在抓取全站主题列表（目录将覆盖全部主题）…", flush=True)
        discussions, tag_names = fetch_all_discussions()
        if args.limit > 0:
            discussions = discussions[: args.limit]
        scanned = len(discussions)

    print(f"扫描 {scanned} 个主题，本次需读取正文 {len(discussions)} 个（旧贴复用本地数据）…")
    fresh_posts: list[dict] = []
    failed_ids: set[str] = set()  # 正文抓取失败的新贴：不入目录，下次增量还能重试
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(fetch_post, d["relationships"]["firstPost"]["data"]["id"]): d
            for d in discussions
            if d.get("relationships", {}).get("firstPost", {}).get("data")
        }
        for future in as_completed(futures):
            disc = futures[future]
            try:
                fresh_posts.append(build_post(disc, future.result(), tag_names, ref))
            except Exception as exc:  # noqa: BLE001
                failed_ids.add(str(disc.get("id", "")))
                print(f"  跳过 {disc.get('id')}: {exc}")
    if failed_ids:
        print(f"  {len(failed_ids)} 个新贴正文抓取失败，暂不写入目录，下次同步重试")
    # 只保留带编号的专辑贴（排除目录帖、公告等）
    album_posts = [p for p in fresh_posts if p.get("no")]
    skipped = len(fresh_posts) - len(album_posts)
    if skipped:
        print(f"已排除 {skipped} 个非专辑主题（无编号）")

    # 新旧合并：新贴覆盖同 id 旧贴，按发帖时间倒序
    by_id = {str(p.get("id", "")): p for p in old_posts}
    for p in album_posts:
        by_id[str(p.get("id", ""))] = p
    posts = sorted(by_id.values(), key=lambda x: x.get("createdAt", ""), reverse=True)
    print(f"本次新增 {len(album_posts)} 篇，现有 {len(posts)} 篇专辑正文")

    if not args.no_covers:
        limit = args.cover_limit if args.cover_limit > 0 else 0
        print(f"正在下载封面（上限 {limit or '不限'} 张）…", flush=True)
        n = download_covers(posts, root / "assets" / "covers", limit=limit)
        print(f"已保存 {n} 张新封面到 assets/covers/")

    print("正在合并目录…")
    # 正文失败的贴不入目录，避免其 id 进入 known_ids 后再也不会重试
    catalogable = [d for d in discussions if str(d.get("id", "")) not in failed_ids]
    fresh_catalog = build_catalog_from_discussions(catalogable, tag_names)
    by_key = {str(i.get("discussionId") or i.get("no") or ""): i for i in old_catalog}
    for i in fresh_catalog:
        by_key[str(i.get("discussionId") or i.get("no") or "")] = i
    catalog = sorted(by_key.values(), key=catalog_sort_key)
    print(f"目录共 {len(catalog)} 条（新增 {len(fresh_catalog)} 条，覆盖论坛全部主题）")
    enrich_catalog_from_posts(catalog, posts, root / "data" / "catalog_meta.json", ref)
    artist_map = apply_artist_canonical(posts, catalog)

    payload = {
        "meta": {
            "site": "搜搜原声 SSOST",
            "forum": BASE,
            "generatedAt": (
                existing_meta.get("generatedAt")
                if not args.full and not album_posts and existing_meta.get("generatedAt")
                else datetime.now(timezone.utc).isoformat(timespec="seconds")
            ),
            "postCount": len(posts),
            "catalogCount": len(catalog),
            "tagGroups": TAG_GROUPS,
            "refCount": len(ref.get("albums") or {}),
        },
        "posts": posts,
        "catalog": catalog,
        "artists": ref.get("artists") or {},
        "artistAliases": artist_map,
        "artistLetters": build_artist_letters(posts, catalog),
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    # 站点数据包：首屏 site.js + 按需 details.js + 延迟加载 catalog.js
    artist_index = build_artist_index(posts, catalog, artist_letter)
    payload["artists"] = artist_index
    site_path, albums_path, details_path, catalog_path = write_site_files(
        payload, out.parent, artist_letter, artist_index
    )
    print(f"已写入 {out}：{len(posts)} 个主题，{len(catalog)} 条目录")
    print(f"已写入 {site_path.name}（{site_path.stat().st_size/1024:.0f} KB）、"
          f"{albums_path.name}（{albums_path.stat().st_size/1024:.0f} KB）、"
          f"{details_path.name}（{details_path.stat().st_size/1024:.0f} KB）"
          f"与 {catalog_path.name}（{catalog_path.stat().st_size/1024:.0f} KB）")


if __name__ == "__main__":
    main()
