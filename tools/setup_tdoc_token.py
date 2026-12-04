#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 WorkBuddy 宿主网关提取腾讯文档 token，加密写入 GitHub Actions Secret。

用途：GitHub Actions 用 Secret `TDOC_OAUTH_ACCESS_TOKEN` 全自动抓取腾讯文档
《搜搜原声SSOST》的城通网盘链接。token 由 WorkBuddy 宿主签发，过期后
重新登录腾讯文档连接器，再运行本脚本刷新 Secret 即可。

用法（在本机 WorkBuddy 环境的终端里运行）：
    python tools/setup_tdoc_token.py

依赖：pynacl（pip install pynacl）。GitHub token 从本机 git 凭据读取，
也可用环境变量 GITHUB_TOKEN 指定。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

try:
    from nacl.public import PublicKey, SealedBox
except ImportError:
    print("缺少依赖，请先执行：python -m pip install pynacl")
    sys.exit(1)

REPO = os.environ.get("SSOST_REPO", "ssost/ssost.github.io")
SECRET_NAME = "TDOC_OAUTH_ACCESS_TOKEN"
API = "https://api.github.com"


def github_token() -> str:
    env = os.environ.get("GITHUB_TOKEN", "").strip()
    if env:
        return env
    # 从 git 凭据管理器读取（与 deploy.sh 同一账号）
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


def api(url: str, token: str, method: str = "GET", payload: dict | None = None) -> dict:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "ssost-deploy",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


def host_token() -> str:
    """从 WorkBuddy 宿主 MCP 网关提取腾讯文档 personal token。"""
    cfg_raw = os.environ.get("CODEBUDDY_MCP_CONFIG", "")
    if not cfg_raw:
        raise RuntimeError("未检测到 CODEBUDDY_MCP_CONFIG，请在 WorkBuddy 环境里运行本脚本")
    cfg = json.loads(cfg_raw)
    servers = cfg.get("mcpServers") or {}
    srv = servers.get("connector-proxy") or servers.get("workbuddy") or {}
    url = srv.get("url", "")
    headers = {
        k: v for k, v in (srv.get("headers") or {}).items()
        if isinstance(k, str) and isinstance(v, str) and v
    }
    if not url.endswith("/mcp"):
        raise RuntimeError("未找到宿主 MCP 网关配置")
    req = urllib.request.Request(url + "/internal/tencent-docs/tokens", headers=headers, method="GET")
    # 网关在本地，固定不走代理
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    personal = data.get("personal") or {}
    if not personal.get("available") or not personal.get("token"):
        raise RuntimeError("腾讯文档连接器不可用，请先在 WorkBuddy 里打开并授权该文档")
    return personal["token"]


def main() -> int:
    print("[1/3] 从 WorkBuddy 提取腾讯文档 token…")
    try:
        tdoc = host_token()
    except Exception as exc:  # noqa: BLE001
        print("  ✗", exc)
        return 1
    print(f"  ✓ token 长度 {len(tdoc)}")

    print("[2/3] 读取 GitHub 凭据与仓库公钥…")
    gh = github_token()
    if not gh:
        print("  ✗ 未找到 GitHub 凭据，请先运行 bash deploy.sh --login 或设置 GITHUB_TOKEN")
        return 1
    key = api(f"{API}/repos/{REPO}/actions/secrets/public-key", gh)
    pub = PublicKey(base64.b64decode(key["key"]))

    print(f"[3/3] 加密写入 Secret {SECRET_NAME}…")
    sealed = SealedBox(pub).encrypt(tdoc.encode("utf-8"))
    api(
        f"{API}/repos/{REPO}/actions/secrets/{SECRET_NAME}",
        gh,
        method="PUT",
        payload={"encrypted_value": base64.b64encode(sealed).decode(), "key_id": key["key_id"]},
    )
    print(f"  ✓ 完成。GitHub Actions 现在可以用新 token 全自动抓取腾讯文档。")
    print(f"  验证：<https://github.com/{REPO}/actions> → 同步论坛数据 → Run workflow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
