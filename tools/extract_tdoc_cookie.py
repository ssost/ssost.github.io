#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从本机浏览器的 Cookie 库里提取腾讯文档登录态（只读，不修改任何数据）。

用于给 GitHub Actions 配置 TENCENT_DOCS_COOKIE —— CI 需要登录态才能读取
腾讯文档智能表格的「城通网盘链接」列。

支持：
    · Chrome / Edge（读取用户 profile 的 Cookies 库）
    · WorkBuddy 内置浏览器（Electron session 的分区 Cookie 库）

用法：
    python tools/extract_tdoc_cookie.py                # 自动找可用来源
    python tools/extract_tdoc_cookie.py --source chrome
    python tools/extract_tdoc_cookie.py --test          # 只测试，不打印 Cookie
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

CHROME_BASES = [
    ("Chrome", r"%LOCALAPPDATA%\Google\Chrome\User Data"),
    ("Edge", r"%LOCALAPPDATA%\Microsoft\Edge\User Data"),
]
WB_SESSION = r"%USERPROFILE%\.workbuddy\app\session"
TARGET_HOSTS = ("docs.qq.com", "tdocs.qq.com", ".qq.com")


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_unprotect(data: bytes) -> bytes:
    """Windows DPAPI 解密（Electron 的 os_crypt 用它保护 AES 密钥）。"""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buf = ctypes.create_string_buffer(data, len(data))
    blob = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def find_aes_key() -> bytes | None:
    """取 Electron session 的 AES 密钥。"""
    ls = Path(os.path.expandvars(WB_SESSION)) / "Local State"
    if not ls.exists():
        return None
    try:
        j = json.loads(ls.read_text(encoding="utf-8"))
        ek = (j.get("os_crypt") or {}).get("encrypted_key")
        if not ek:
            return None
        return dpapi_unprotect(base64.b64decode(ek)[5:])
    except Exception:  # noqa: BLE001
        return None


def decrypt_value(enc: bytes, key: bytes) -> str:
    """解密 Chromium v10+ 的 cookie 值（AES-256-CBC + 前 3 字节 SHA256 校验）。"""
    if not enc:
        return ""
    if not enc.startswith(b"v10") and not enc.startswith(b"v11"):
        return ""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    iv = enc[3:15]
    data = enc[15:]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = dec.update(data) + dec.finalize()
    plain = plain[:-16] if plain.endswith(b"\x00" * 16) else plain
    try:
        import hashlib

        if hashlib.sha256(plain[:32]).digest()[:3] == plain[:3]:
            return plain[32:].decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        pass
    return plain[32:].decode("utf-8", "ignore")


def read_cookie_db(path: Path) -> list[tuple]:
    """读 cookie 库（必要时复制到临时目录，避开运行中浏览器的锁）。"""
    tmp = None
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        try:
            tmp = Path(tempfile.mkdtemp()) / "Cookies"
            shutil.copy(path, tmp)
            con = sqlite3.connect(f"file:{tmp.as_posix()}?mode=ro", uri=True)
        except Exception:  # noqa: BLE001
            return []
    try:
        rows = con.execute(
            "select host_key, name, encrypted_value, value from cookies"
        ).fetchall()
        return rows
    except sqlite3.Error:
        return []
    finally:
        con.close()
        if tmp and tmp.parent.exists():
            shutil.rmtree(tmp.parent, ignore_errors=True)


def collect_chrome() -> list[tuple]:
    found = []
    for name, base in CHROME_BASES:
        base_path = Path(os.path.expandvars(base))
        if not base_path.exists():
            continue
        for prof in sorted(base_path.glob("Default")) + sorted(base_path.glob("Profile *")):
            db = prof / "Network" / "Cookies"
            if not db.exists():
                continue
            for row in read_cookie_db(db):
                found.append((f"{name}/{prof.name}", row))
    return found


def collect_electron() -> list[tuple]:
    found = []
    base = Path(os.path.expandvars(WB_SESSION)) / "Partitions"
    if not base.exists():
        return found
    for part in sorted(base.iterdir()):
        db = part / "Network" / "Cookies"
        if not db.exists():
            continue
        for row in read_cookie_db(db):
            found.append((f"WorkBuddy/{part.name}", row))
    return found


def build_cookie(rows: list[tuple], aes_key: bytes | None, prefix_filter: str = "") -> str:
    """把 cookie 行拼成请求头字符串。"""
    parts: dict[str, str] = {}
    for _src, row in rows:
        host, name, enc, plain = row[0], row[1], row[2], row[3]
        if not any(h in host for h in TARGET_HOSTS):
            continue
        value = ""
        if plain:
            value = plain.decode("utf-8", "ignore") if isinstance(plain, bytes) else plain
        elif enc and aes_key:
            try:
                value = decrypt_value(enc, aes_key)
            except Exception:  # noqa: BLE001
                value = ""
        if value:
            parts[f"{host}|{name}"] = value
    cookie = "; ".join(f"{k.split('|', 1)[1]}={v}" for k, v in parts.items())
    # HTTP 头只接受 latin-1，剔除非法字符
    cookie = "".join(ch for ch in cookie if ord(ch) < 256)
    return cookie.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="", help="chrome / electron / auto")
    parser.add_argument("--test", action="store_true", help="只测试可用性，不打印 Cookie")
    args = parser.parse_args()

    aes_key = find_aes_key()
    sources = {
        "chrome": collect_chrome,
        "electron": collect_electron,
    }
    order = [args.source] if args.source in sources else ["electron", "chrome"]

    for src in order:
        try:
            rows = sources[src]()
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            continue
        cookie = build_cookie(rows, aes_key)
        if not cookie or "=" not in cookie:
            continue
        has_docs = any(
            r[1] in ("p_skey", "p_tkey", "skey", "uin", "sk_tkey", "luin")
            for r in rows if ".qq.com" in r[0]
        )
        print(f"来源 {src}：{len(rows)} 条 cookie，拼接长度 {len(cookie)}"
              f"{'（含登录票据）' if has_docs else '（未见登录票据）'}", file=sys.stderr)
        if args.test:
            return 0 if has_docs else 1
        # stdout 只输出 Cookie 本身，方便 shell 捕获
        sys.stdout.write(cookie)
        return 0

    print("未找到可用的腾讯文档 Cookie。请确认浏览器已登录腾讯文档后重试。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
