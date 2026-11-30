@echo off
setlocal
cd /d "%~dp0"

echo ==============================================================
echo  PII 쉴드 - GitHub 저장소(kijung4290/pii-shield) 생성 및 최초 배포
echo ==============================================================
echo.

where gh >nul 2>nul
if errorlevel 1 (
  echo [오류] GitHub CLI(gh)가 설치되어 있지 않습니다.
  pause
  exit /b 1
)

if not exist ".git" (
  git init -b main
)

git add .
git commit -m "feat: PII 쉴드 v1.0.0 최초 릴리스 (로컬 무료 OCR·직접 가림·자동 업데이트)"

gh repo view kijung4290/pii-shield >nul 2>nul
if errorlevel 1 (
  gh repo create kijung4290/pii-shield --public --source=. --remote=origin --push
) else (
  git remote get-url origin >nul 2>nul || git remote add origin https://github.com/kijung4290/pii-shield.git
  git push -u origin main
)

git tag -f v1.0.0
git push -f origin v1.0.0

echo.
echo [완료] GitHub 저장소 생성 및 v1.0.0 태그 푸시가 끝났습니다.
echo        GitHub Actions가 Windows 설치 파일을 자동 빌드해 Releases에 게시합니다.
echo        https://github.com/kijung4290/pii-shield/actions
pause
