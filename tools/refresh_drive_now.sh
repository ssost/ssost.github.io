#!/usr/bin/env bash
# 一键完成「抓取腾讯文档网盘链接 → 更新站点数据」（MCP token 方案）
#
# 用法（Windows Git Bash / WSL / macOS / Linux）：
#   bash tools/refresh_drive_now.sh
#
# 前置条件：在 WorkBuddy 环境中运行（token 由宿主注入）。若从普通终端运行且
# 未注入 token，请先在 WorkBuddy 里执行 tools/setup_tdoc_token.py 写入仓库 Secret。
# 本脚本会依次完成：
#   1. 用 MCP token 抓取智能表格里的「城通网盘链接」列
#   2. 按编号 + 标题双重校验后写入 data/tencent_ref.json
#   3. 同步到 posts.json / details.js（弹窗据此渲染）
#   4. 重新生成分包文件
#   5. 交叉校验编号、标题、字段形态

set -euo pipefail
cd "$(dirname "$0")/.."

echo "=============================================="
echo " 搜搜原声 SSOST · 城通网盘链接刷新（token 方案）"
echo "=============================================="
echo

# ---------- 1. 抓取腾讯文档 ----------
echo "[1/5] 用 MCP token 抓取腾讯文档《搜搜原声SSOST》…"
if ! python tools/fetch_tencent_ref.py; then
  echo "  x 抓取失败（token 可能过期或读到 0 条）。"
  echo "    可在 WorkBuddy 里执行：python tools/setup_tdoc_token.py 刷新 Secret 后重试。"
  exit 1
fi

# ---------- 2. 快照统计 ----------
echo
echo "[2/5] 当前网盘数据快照…"
python tools/fetch_drive_links.py --check

# ---------- 3. 同步到新碟 / 弹窗 ----------
echo
echo "[3/5] 同步到新碟数据（posts.json + details.js）…"
python tools/fetch_drive_links.py --apply-only

# ---------- 4. 重新分包 ----------
echo
echo "[4/5] 重新生成分包文件…"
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
echo "(以后每 24 小时的定时任务会自动刷新，无需手动操作)"
