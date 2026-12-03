@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ===========================================================
REM  搜搜原声 SSOST · 城通网盘链接刷新（Windows 双击运行）
REM
REM  前置：用 Chrome 或 Edge 登录腾讯文档，并打开
REM        https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z
REM ===========================================================

echo.
echo ==============================================
echo  搜搜原声 SSOST - 城通网盘链接刷新
echo ==============================================
echo.

cd /d "%~dp0.."

REM ---------- 1. 提取 Cookie ----------
echo [1/5] 从本机浏览器提取腾讯文档登录态...
set "COOKIE="
for /f "usebackq delims=" %%C in (`python tools\extract_tdoc_cookie.py 2^>nul`) do set "COOKIE=%%C"

if "!COOKIE!"=="" (
    echo   x 没有提取到登录 Cookie。
    echo.
    echo   请按下面三步操作：
    echo    1^) 用 Chrome 或 Edge 登录腾讯文档
    echo       ^(必须是这份智能表格的所有者 / 有权限的账号^)
    echo    2^) 打开这个地址：
    echo       https://docs.qq.com/smartsheet/DQnRNc0xUY1doE1Z
    echo       确认能看到「城通网盘链接」那一列
    echo    3^) 回到这里重新运行本文件
    echo.
    pause
    exit /b 1
)
echo   v 已提取 (长度 !COOKIE!)

REM ---------- 2. 写入 Secret ----------
echo.
echo [2/5] 校验 Cookie 并写入仓库 Secret...
set "TENCENT_DOCS_COOKIE=!COOKIE!"
python tools\setup_drive_cookie.py --cookie "!COOKIE!"
if errorlevel 1 (
    echo   x Cookie 校验失败或写入失败。
    echo     常见原因：登录的不是文档所有者账号 / Cookie 已过期 / 还没打开过该文档。
    pause
    exit /b 1
)

REM ---------- 3. 抓取文档 ----------
echo.
echo [3/5] 在线抓取腾讯文档的城通网盘链接...
python tools\fetch_drive_links.py --strict
if errorlevel 1 (
    echo   x 抓取失败。
    pause
    exit /b 1
)

REM ---------- 4. 同步到新碟 ----------
echo.
echo [4/5] 同步到新碟数据并重新分包...
python tools\fetch_drive_links.py --apply-only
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
echo ^(以后每 6 小时的定时任务会自动刷新^)
echo.
pause
