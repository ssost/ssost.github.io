@echo off
chcp 65001 >nul
REM 搜搜原声 SSOST · 一键部署脚本（Windows 命令行 / PowerShell 均可运行）
REM
REM 用法：
REM   deploy.bat                 提交本地改动并推送到 GitHub Pages 仓库
REM   deploy.bat "提交说明"        自定义提交说明
REM   deploy.bat --login         先重新登录 GitHub（账号登错时用），再提交推送
REM   deploy.bat --login "提交说明"
REM
REM 推送时如提示凭据：用户名 = GitHub 用户名，密码 = Personal Access Token
setlocal enabledelayedexpansion
cd /d "%~dp0"

set LOGIN=0
set MSG=chore: 更新站点数据与样式
if /i "%~1"=="--login" (
  set LOGIN=1
  if not "%~2"=="" set MSG=%~2
) else (
  if not "%~1"=="" set MSG=%~1
)

if "%LOGIN%"=="1" (
  echo [0/4] 清除旧凭据并重新登录 GitHub...
  cmdkey /delete:git:https://github.com >nul 2>&1
  rem Windows cmd 无 printf，用 echo 组合产生同样的凭据输入
  (echo protocol=https& echo host=github.com& echo.) | git credential reject >nul 2>&1
  git credential-manager github login
  if errorlevel 1 (
    echo 登录失败，请检查网络后重试
    exit /b 1
  )
  echo 登录成功
)

echo [1/4] 同步远端历史...
git fetch origin main || echo   (拉取失败，可能是网络波动，将继续尝试推送)

echo [2/4] 暂存并提交...
git add -A
git diff --cached --quiet
if errorlevel 1 (
  echo 提交：!MSG!
  git commit -m "!MSG!"
) else (
  echo 没有需要提交的改动，直接推送
)

echo [3/4] 推送到 https://github.com/ssost/ssost.github.io.git ...
set /a N=0
:retry
git push origin HEAD:main
if errorlevel 1 (
  set /a N+=1
  if !N! GEQ 5 (
    echo 推送失败，请检查网络代理或改用浏览器上传方式（见 部署教程.md）
    exit /b 1
  )
  echo   第 !N! 次推送失败，5 秒后重试...
  timeout /t 5 >nul
  goto retry
)

echo [4/4] 完成
echo 推送成功：https://ssost.github.io/ （Pages 约 1 分钟内自动发布）
endlocal
