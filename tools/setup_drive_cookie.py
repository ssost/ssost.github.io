#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把腾讯文档 Cookie 写入 GitHub 仓库 Secret（TENCENT_DOCS_COOKIE）。

用途
----
新碟详情弹窗里的「城通网盘下载」与「SSOSTVIP成员查看」提示来自腾讯文档
《搜搜原声SSOST》智能表格的「城通网盘链接」列。CI 定时刷新需要登录态，
本脚本把浏览器里复制的 Cookie 加密后写进仓库 Secret。

用法
----
    python tools/setup_drive_cookie.py                # 交互式：粘贴 Cookie
    python tools/setup_drive_cookie.py --cookie "..."  # 直接传入
    python tools/setup_drive_cookie.py --test           # 只测当前 Cookie 是否可用

取 Cookie 的方法
----------------
1. 用**文档所有者账号**登录腾讯文档（需对该文档有查看/编辑权限）
2. 打开 https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z
3. F12 → Network → 刷新页面 → 点任意 docs.qq.com 请求
   → Request Headers → 复制整条 Cookie 的值
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    from nacl.public import PublicKey, SealedBox
except ImportError:  # pragma: no cover
    print("缺少依赖，请先执行：python -m pip install pynacl")
    sys.exit(1)

REPO = os.environ.get("SSOST_REPO", "ssost/ssost.github.io")
SECRET_NAME = "TENCENT_DOCS_COOKIE"
DOC_ID = "DQnRNc0xUY1doE1Z"
KEY_URL = "https://api.github.com/repos/{repo}/actions/secrets/public-key"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120"


def git_token() -> str:
    """从 git credential 取已登录的 GitHub 令牌。"""
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    return ""


def api(url: str, token: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "SSOST-Secret-Setup",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = resp.read().decode("utf-8", "ignore")
    return json.loads(body) if body.strip() else {}


def test_cookie(cookie: str) -> tuple[bool, str]:
    """用 Cookie 试着读一次文档，确认可用。"""
    url = f"https://docs.qq.com/dop-api/opendoc?id={DOC_ID}&normal=1&outformat=1&noEscape=1"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Cookie": cookie,
            "Referer": f"https://docs.qq.com/smartsheet/{DOC_ID}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status = resp.status
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return False, "HTTP 401：Cookie 无效或已过期，请重新复制"
        return False, f"HTTP {exc.code}：{exc.reason}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if status != 200:
        return False, f"HTTP {status}：文档返回异常"
    text = raw.decode("utf-8", "ignore")
    if len(raw) < 200:
        return False, f"返回内容过短（{len(raw)} 字节），Cookie 可能无效"
    import re

    # 腾讯文档在 Cookie 无效时会返回 200 + isBlankPage 占位 JSON，必须排除
    if re.search(r'"isBlankPage"\s*:\s*true', text) or '"isNewProject":true' in text:
        return False, "返回的是空白占位页，说明 Cookie 未通过鉴权，请重新复制"

    hits = len(re.findall(r"ctfile\.com|SSOSTVIP", text))
    if hits:
        return True, f"读取成功，响应 {len(raw)//1024} KB，命中网盘/VIP 关键字 {hits} 处"
    # 至少要能看到表格字段名，否则不算成功
    if re.search(r"城通网盘|标题", text):
        return True, f"读取成功，响应 {len(raw)//1024} KB（表头已识别，网盘关键字待确认）"
    return False, "返回内容不像智能表格数据，请确认 Cookie 与文档 ID 是否匹配"


def put_secret(token: str, name: str, value: str) -> None:
    key_info = api(KEY_URL.format(repo=REPO), token)
    key_id = key_info["key_id"]
    pub = PublicKey(base64.b64decode(key_info["key"]))
    sealed = SealedBox(pub).encrypt(value.encode("utf-8"))
    payload = {
        "encrypted_value": base64.b64encode(sealed).decode(),
        "key_id": key_id,
    }
    api(
        f"https://api.github.com/repos/{REPO}/actions/secrets/{name}",
        token,
        method="PUT",
        payload=payload,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cookie", default="", help="直接传入 Cookie 字符串")
    parser.add_argument("--repo", default=REPO, help="目标仓库 owner/name")
    parser.add_argument("--test", action="store_true", help="只测试 Cookie，不写入")
    parser.add_argument("--skip-test", action="store_true", help="写入时不先测试")
    args = parser.parse_args()

    cookie = args.cookie.strip()
    if not cookie:
        print("请粘贴腾讯文档的 Cookie（浏览器 F12 → Network → 任意 docs.qq.com 请求 → Request Headers → Cookie）")
        print("（粘贴后按回车，输入不回显）")
        try:
            cookie = getpass.getpass("Cookie: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消")
            return 1
    if not cookie:
        print("✗ Cookie 为空")
        return 1

    print("正在测试 Cookie…")
    ok, msg = test_cookie(cookie)
    print(("✓ " if ok else "✗ ") + msg)
    if not ok:
        if args.test:
            return 1
        print("  Cookie 无效，可加 --skip-test 强制写入（不建议）")
        return 1
    if args.test:
        return 0

    if not args.skip_test:
        token = git_token()
        if not token:
            print("✗ 未找到 GitHub 凭据，请先执行：git credential-manager github login --username ssost --browser")
            return 1
        print(f"正在写入 {args.repo} 的 Secret：{SECRET_NAME} …")
        put_secret(token, SECRET_NAME, cookie)
        print("✓ 已写入。下次 Actions 触发时会自动使用。")
        print("  可在仓库 Actions → 同步论坛数据 → Run workflow 手动触发验证。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
