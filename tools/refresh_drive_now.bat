@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ===========================================================
REM  搜搜原声 SSOST · 城通网盘链接刷新（MCP token 方案，Windows 双击运行）
REM
REM  前置：在 WorkBuddy 环境中运行（token 由宿主注入）。若从普通终端运行
REM        且未注入 token，请先执行 python tools\setup_tdoc_token.py 写入 Secret。
REM ===========================================================

echo.
echo ==============================================
echo  搜搜原声 SSOST - 城通网盘链接刷新（token 方案）
echo ==============================================
echo.

cd /d "%~dp0.."

REM ---------- 1. 抓取腾讯文档 ----------
echo [1/5] 用 MCP token 抓取腾讯文档《搜搜原声SSOST》...
python tools\fetch_tencent_ref.py
if errorlevel 1 (
    echo   x 抓取失败（token 可能过期或读到 0 条）。
    echo     可在 WorkBuddy 里执行：python tools\setup_tdoc_token.py 刷新 Secret 后重试。
    pause
    exit /b 1
)

REM ---------- 2. 快照统计 ----------
echo.
echo [2/5] 当前网盘数据快照...
python tools\fetch_drive_links.py --check

REM ---------- 3. 同步到新碟 / 弹窗 ----------
echo.
echo [3/5] 同步到新碟数据（posts.json + details.js）...
python tools\fetch_drive_links.py --apply-only
if errorlevel 1 (
    echo   x 同步失败。
    pause
    exit /b 1
)

REM ---------- 4. 重新分包 ----------
echo.
echo [4/5] 重新生成分包文件...
python tools\split_payload.py

REM ---------- 5. 校验 ----------
echo.
echo [5/5] 校验编号与标题是否一一对应...
python tools\verify_drive.py

echo.
echo ==============================================
echo  v 全部完成
echo ==============================================
echo.
echo 接下来发布上线，在本目录执行：
echo    git add -A ^&^& git commit -m "更新城通网盘链接"
echo    python tools\push_to_github.py
echo.
echo ^(以后每 24 小时的定时任务会自动刷新，无需手动操作^)
echo.
pause
