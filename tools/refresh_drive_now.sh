#!/usr/bin/env bash
# 一键完成「登录腾讯文档 → 抓取网盘链接 → 更新站点」
#
# 用法（Git Bash / WSL / macOS / Linux）：
#   bash tools/refresh_drive_now.sh
#
# 前置：先用 Chrome 或 Edge 登录腾讯文档，并打开
#       https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z
set -euo pipefail
cd "$(dirname "$0")/.."

echo "① 检查本机浏览器里的腾讯文档登录态…"
COOKIE="$(python tools/extract_tdoc_cookie.py)"
if [ -z "$COOKIE" ]; then
  echo "✗ 没提取到登录 Cookie。请先在 Chrome/Edge 登录腾讯文档并打开该智能表格，再重试。"
  exit 1
fi
echo "   已提取，长度 ${#COOKIE}"

echo "② 测试 Cookie 并写入仓库 Secret…"
if ! TENCENT_DOCS_COOKIE="$COOKIE" python tools/setup_drive_cookie.py --cookie "$COOKIE"; then
  echo "✗ Cookie 校验失败或写入失败，请确认登录的是文档所有者账号。"
  exit 1
fi

echo "③ 在线抓取文档网盘链接…"
TENCENT_DOCS_COOKIE="$COOKIE" python tools/fetch_drive_links.py --strict

echo "④ 同步到新碟数据并重新分包…"
python tools/fetch_drive_links.py --apply-only
python tools/split_payload.py

echo "⑤ 校验编号与标题是否一一对应…"
python tools/verify_drive.py

echo
echo "✓ 全部完成。执行 git add/commit && python tools/push_to_github.py 即可上线。"
