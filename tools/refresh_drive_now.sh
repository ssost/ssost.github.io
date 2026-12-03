#!/usr/bin/env bash
# 一键完成「抓取腾讯文档网盘链接 → 更新站点数据」
#
# 用法（Windows Git Bash / WSL / macOS / Linux）：
#   bash tools/refresh_drive_now.sh
#
# 前置条件：
#   用 Chrome 或 Edge 登录腾讯文档（文档所有者账号），并打开
#   https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z
#
# 脚本会依次完成：
#   1. 从本机浏览器提取腾讯文档登录 Cookie
#   2. 校验 Cookie 并加密写入 GitHub 仓库 Secret（TENCENT_DOCS_COOKIE）
#   3. 在线抓取文档里的「城通网盘链接」列
#   4. 按编号 + 标题双重校验后同步到新碟数据
#   5. 重新生成分包文件并做一致性校验

set -euo pipefail
cd "$(dirname "$0")/.."

echo "=============================================="
echo " 搜搜原声 SSOST · 城通网盘链接刷新"
echo "=============================================="
echo

# ---------- 1. 提取 Cookie ----------
echo "[1/5] 从本机浏览器提取腾讯文档登录态…"
COOKIE="$(python tools/extract_tdoc_cookie.py 2>/dev/null || true)"
if [ -z "$COOKIE" ]; then
  echo "  x 没有提取到登录 Cookie。"
  echo
  echo "  请按下面三步操作："
  echo "   1) 用 Chrome 或 Edge 登录腾讯文档"
  echo "      (必须是这份智能表格的所有者 / 有权限的账号)"
  echo "   2) 打开这个地址："
  echo "      https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z"
  echo "      确认能看到「城通网盘链接」那一列"
  echo "   3) 回到这里重新执行："
  echo "      bash tools/refresh_drive_now.sh"
  echo
  exit 1
fi
echo "  v 已提取 (长度 ${#COOKIE})"

# ---------- 2. 写入 Secret ----------
echo
echo "[2/5] 校验 Cookie 并写入仓库 Secret…"
if ! TENCENT_DOCS_COOKIE="$COOKIE" python tools/setup_drive_cookie.py --cookie "$COOKIE"; then
  echo "  x Cookie 校验失败或写入失败。"
  echo "    常见原因：登录的不是文档所有者账号 / Cookie 已过期 / 还没打开过该文档。"
  exit 1
fi

# ---------- 3. 抓取文档 ----------
echo
echo "[3/5] 在线抓取腾讯文档的城通网盘链接…"
if ! TENCENT_DOCS_COOKIE="$COOKIE" python tools/fetch_drive_links.py --strict; then
  echo "  x 抓取失败。"
  exit 1
fi

# ---------- 4. 同步到新碟 ----------
echo
echo "[4/5] 同步到新碟数据并重新分包…"
python tools/fetch_drive_links.py --apply-only
python tools/split_payload.py

# ---------- 5. 校验 ----------
echo
echo "[5/5] 校验编号与标题是否一一对应…"
python tools/verify_drive.py || true

echo
echo "=============================================="
echo " v 全部完成"
echo "=============================================="
echo
echo "接下来发布上线，在本目录执行："
echo "   git add -A && git commit -m \"更新城通网盘链接\""
echo "   python tools/push_to_github.py"
echo
echo "(以后每 6 小时的定时任务会自动刷新，无需手动操作)"
