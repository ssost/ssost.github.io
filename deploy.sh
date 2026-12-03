#!/usr/bin/env bash
# 搜搜原声 SSOST · 一键部署脚本（Windows Git Bash / macOS / Linux 通用）
#
# 用法：
#   bash deploy.sh                 提交本地改动并推送到 GitHub Pages 仓库
#   bash deploy.sh "说明文字"        自定义提交说明
#   bash deploy.sh --login         先重新登录 GitHub（账号登错时用），再提交推送
#   bash deploy.sh --login "说明文字"
#
# 推送时如提示凭据：用户名 = GitHub 用户名，密码 = Personal Access Token

set -e
cd "$(dirname "$0")"

REMOTE="${SSOST_REMOTE:-https://github.com/ssost/ssost.github.io.git}"
BRANCH="${SSOST_BRANCH:-main}"
LOGIN=0
MSG="chore: 更新站点数据与样式"

if [ "$1" = "--login" ]; then
  LOGIN=1
  shift
fi
if [ -n "$1" ]; then
  MSG="$1"
fi

if [ "$LOGIN" = "1" ]; then
  echo "[0/4] 清除旧凭据并重新登录 GitHub…"
  printf "protocol=https\nhost=github.com\n\n" | git credential reject >/dev/null 2>&1 || true
  git credential-manager github login || {
    echo "登录失败，请检查网络后重试"; exit 1;
  }
  echo "登录成功"
fi

echo "[1/4] 同步远端历史…"
git fetch origin "$BRANCH" || echo "  (拉取失败，可能是网络代理波动，将继续尝试推送)"

echo "[2/4] 暂存并提交…"
git add -A
if git diff --cached --quiet; then
  echo "  没有需要提交的改动，直接推送"
else
  echo "  提交：$MSG"
  git commit -m "$MSG"
fi

echo "[3/4] 推送到 $REMOTE ($BRANCH)…"
for i in 1 2 3 4 5; do
  if git push origin "HEAD:$BRANCH"; then
    echo "[4/4] 推送成功：https://ssost.github.io/ （Pages 约 1 分钟内自动发布）"
    exit 0
  fi
  echo "  第 $i 次推送失败（多为网络代理波动），5 秒后重试…"
  sleep 5
done

echo "✗ 推送失败：请检查网络代理、仓库权限，或改用浏览器上传方式（见 部署教程.md 第三节）"
exit 1
