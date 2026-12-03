#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 GitHub REST API（Git Data API）把站点发布到仓库。

为什么需要它：部分网络环境下 git 的 smart-HTTP（CONNECT 隧道 + 分块传输）会被代理拦截
（CONNECT tunnel failed / HTTP2 framing error），而 api.github.com 走普通 HTTP 反而通畅。
本脚本直接走 REST：blob → tree → commit → ref，全程无需 git push。

用法：
    python tools/push_to_github.py                       # 发布到默认仓库
    python tools/push_to_github.py --repo owner/name      # 指定仓库
    python tools/push_to_github.py --dry-run              # 只检查，不上传

Token 读取顺序：
    1) 环境变量 GITHUB_TOKEN / GH_TOKEN
    2) git credential fill（Git Credential Manager 里已登录的账号）
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = os.environ.get("SSOST_REPO", "ssost/ssost.github.io")
BRANCH = os.environ.get("SSOST_BRANCH", "main")
API = "https://api.github.com"


# ---------- 基础请求 ----------
def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip()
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


def api(path: str, method: str = "GET", payload=None, token: str = "", retries: int = 5):
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ssost-site-publisher",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data:
        headers["Content-Type"] = "application/json"

    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=120) as resp:
                raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "ignore")[:300]
            last = f"HTTP {exc.code}: {body}"
            if exc.code in (403, 404, 422):
                raise RuntimeError(f"{method} {path} → {last}") from None
            time.sleep(1.5 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{method} {path} 失败：{last}")


# ---------- 收集文件 ----------
def collect_files() -> list[str]:
    """遍历站点目录，得到需要发布的文件清单（跳过 .git、缓存与本地临时文件）。"""
    skip_dirs = {".git", "__pycache__", ".github_cache"}
    skip_names = {".DS_Store", "Thumbs.db"}
    files: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        parts = rel.split("/")
        if any(p in skip_dirs for p in parts):
            continue
        if path.name in skip_names or path.suffix == ".pyc":
            continue
        if path.name.startswith("_") or rel.startswith("shot-"):
            continue
        files.append(rel)
    return sorted(files)


BLOB_CACHE = ROOT / "tools" / "_blob_cache.json"


def load_blob_cache() -> dict:
    if BLOB_CACHE.exists():
        try:
            return json.loads(BLOB_CACHE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def save_blob_cache(cache: dict) -> None:
    BLOB_CACHE.write_text(json.dumps(cache), encoding="utf-8")


def upload_blob(rel: str, token: str) -> tuple[str, str, int]:
    path = ROOT / rel
    raw = path.read_bytes()
    payload = {
        "content": base64.b64encode(raw).decode("ascii"),
        "encoding": "base64",
    }
    res = api(f"/repos/{DEFAULT_REPO}/git/blobs", "POST", payload, token)
    return rel, res["sha"], len(raw)


def main() -> int:
    global DEFAULT_REPO

    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=DEFAULT_REPO, help="目标仓库 owner/name")
    parser.add_argument("--branch", default=BRANCH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    DEFAULT_REPO = args.repo

    token = get_token()
    if not token:
        print("✗ 找不到 GitHub 凭据：请先 git push 登录一次，或设置环境变量 GITHUB_TOKEN")
        return 1

    user = api("/user", token=token)
    print(f"当前账号：{user.get('login')}")
    repo = api(f"/repos/{DEFAULT_REPO}", token=token)
    print(f"目标仓库：{DEFAULT_REPO}（{repo.get('visibility')}，Pages={repo.get('has_pages')}）")

    files = collect_files()
    total = sum((ROOT / f).stat().st_size for f in files)
    print(f"待发布 {len(files)} 个文件，合计 {total/1024/1024:.1f} MB")
    if args.dry_run:
        for f in files[:10]:
            print("  ", f)
        print("  …")
        return 0

    # 1) 上传 blob（带本地缓存，重复文件免上传）
    print("→ 上传文件内容（blob）…")
    cache = load_blob_cache()
    entries: list[dict] = []
    pending: list[str] = []
    for rel in files:
        path = ROOT / rel
        size = path.stat().st_size
        mtime = int(path.stat().st_mtime)
        # 缓存按仓库隔离：blob sha 虽然由内容决定，但新仓库里并不存在这些对象
        key = f"{DEFAULT_REPO}::{rel}"
        hit = cache.get(key)
        if hit and hit.get("size") == size and hit.get("mtime") == mtime:
            entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": hit["sha"]})
        else:
            pending.append(rel)

    if pending:
        done = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(upload_blob, f, token): f for f in pending}
            for fut in as_completed(futures):
                rel, sha, size = fut.result()
                entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": sha})
                stat = (ROOT / rel).stat()
                cache[f"{DEFAULT_REPO}::{rel}"] = {
                    "sha": sha, "size": size, "mtime": int(stat.st_mtime)
                }
                done += 1
                if done % 200 == 0:
                    save_blob_cache(cache)
                    print(f"   已上传 {done}/{len(pending)}…", flush=True)
        save_blob_cache(cache)
    print(f"   共 {len(entries)} 个文件（本次新上传 {len(pending)} 个）")

    # 2) 创建 tree（分块 + base_tree 累加，避免单请求过大超时）
    print("→ 生成目录树（tree，分块提交）…")
    tree_sha = ""
    chunk_size = 200
    for i in range(0, len(entries), chunk_size):
        payload = {"tree": entries[i: i + chunk_size]}
        if tree_sha:
            payload["base_tree"] = tree_sha
        tree = api(f"/repos/{DEFAULT_REPO}/git/trees", "POST", payload, token)
        tree_sha = tree["sha"]
        print(f"   {min(i + chunk_size, len(entries))}/{len(entries)} → tree {tree_sha[:8]}", flush=True)

    # 3) 创建 commit（保留远端历史）
    parent = ""
    try:
        ref = api(f"/repos/{DEFAULT_REPO}/git/ref/heads/{args.branch}", token=token)
        parent = ref.get("object", {}).get("sha", "")
    except Exception:  # noqa: BLE001
        parent = ""
    commit_payload = {
        "message": "chore: 发布搜搜原声 SSOST 资料站",
        "tree": tree["sha"],
    }
    if parent:
        commit_payload["parents"] = [parent]
    commit = api(f"/repos/{DEFAULT_REPO}/git/commits", "POST", commit_payload, token)
    print(f"   commit sha = {commit['sha']}")

    # 4) 更新分支
    print("→ 更新分支引用…")
    api(
        f"/repos/{DEFAULT_REPO}/git/refs/heads/{args.branch}",
        "PATCH",
        {"sha": commit["sha"], "force": False},
        token,
    )
    print(f"✓ 已发布到 {DEFAULT_REPO}@{args.branch}")
    print(f"  Pages 地址：{repo.get('homepage') or '（等待 GitHub Pages 重新发布，约 1 分钟）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
