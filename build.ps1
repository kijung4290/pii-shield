param(
    [string]$Python = "",
    [string]$Compiler = ""
)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (!$Python) {
        $candidates = @(
            (Join-Path $PSScriptRoot '.venv/Scripts/python.exe'),
            'C:\Users\Owner\AppData\Local\Programs\Python\Python313\python.exe'
        )
        $Python = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if (!$Python) {
            $Python = (Get-Command python -ErrorAction Stop).Source
        }
    }

    & $Python -c "import PyInstaller" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[build] PyInstaller 설치 중..."
        & $Python -m pip install 'pyinstaller>=6.12.0'
        if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 설치 실패' }
    }

    if (!$Compiler) {
        $Compiler = @(
            (Join-Path $env:LOCALAPPDATA 'Programs/Inno Setup 6/ISCC.exe'),
            (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe')
        ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if (!$Compiler) { $Compiler = (Get-Command ISCC.exe -ErrorAction Stop).Source }
    }

    $verMatch = [regex]::Match((Get-Content -Raw -Encoding utf8 -LiteralPath 'updates.py'), '(?m)^VERSION = "(\d+\.\d+\.\d+)"')
    if (!$verMatch.Success) { throw 'updates.py에서 VERSION을 읽을 수 없습니다.' }
    $appVersion = $verMatch.Groups[1].Value
    Write-Host "[build] PII 쉴드 v$appVersion Windows 설치 파일 빌드 시작..."

    # RapidOCR 한국어 모델(det/cls/rec PP-OCRv5)을 1회 추론으로 사전 다운로드해 오프라인 설치본에 포함
    & $Python -c "import io; from PIL import Image, ImageDraw; from ocr_engine import ocr_image_bytes; im=Image.new('RGB',(300,80),'white'); ImageDraw.Draw(im).text((10,20),'TEST 010-1234-5678',fill='black'); b=io.BytesIO(); im.save(b,'PNG'); ocr_image_bytes(b.getvalue()); print('OCR_MODELS_PRELOADED')"

    & $Python -m PyInstaller --noconfirm --clean --windowed --name PIIShield --icon assets/app.ico `
        --add-data 'public;public' `
        --collect-data rapidocr `
        --collect-all onnxruntime `
        --hidden-import uvicorn.logging `
        --hidden-import uvicorn.loops.asyncio `
        --hidden-import uvicorn.protocols.http.h11_impl `
        --hidden-import uvicorn.lifespan.on `
        --hidden-import multipart `
        --exclude-module websockets `
        --exclude-module wsproto `
        --exclude-module torch `
        --exclude-module torchvision `
        --exclude-module torchaudio `
        --exclude-module tensorflow `
        --exclude-module keras `
        --exclude-module tensorboard `
        --exclude-module transformers `
        --exclude-module schift_ko_pii `
        --exclude-module pandas `
        --exclude-module sklearn `
        --exclude-module playwright `
        --exclude-module pytest `
        --exclude-module PySide6 `
        --exclude-module PyQt5 `
        --exclude-module matplotlib `
        --exclude-module scipy `
        --exclude-module tkinter `
        --exclude-module IPython `
        launcher.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 패키징 실패' }

    # 빌드된 EXE를 실제 기동해 /api/status 응답까지 스모크 테스트 (실패 시 릴리스 중단)
    Write-Host "[build] 빌드된 PIIShield.exe 기동 스모크 테스트 중..."
    $exePath = Join-Path $PSScriptRoot 'dist/PIIShield/PIIShield.exe'
    $env:PII_SHIELD_PORT = '18790'
    $env:PII_SHIELD_NO_OPEN = '1'
    $proc = Start-Process -FilePath $exePath -PassThru
    $smokeOk = $false
    try {
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Milliseconds 500
            if ($proc.HasExited) { throw "PIIShield.exe가 비정상 종료되었습니다 (exit code: $($proc.ExitCode))" }
            try {
                $resp = Invoke-RestMethod -Uri 'http://127.0.0.1:18790/api/status' -TimeoutSec 2
                if ($resp.ok -eq $true -and $resp.local_ocr.package_installed -eq $true) {
                    $smokeOk = $true
                    Write-Host "[build] 스모크 테스트 통과: v$($resp.version), OCR=$($resp.local_ocr.package_installed)"
                    break
                }
            } catch {}
        }
        if (-not $smokeOk) { throw 'PIIShield.exe 스모크 테스트 시간 초과' }
    } finally {
        Remove-Item Env:PII_SHIELD_PORT -ErrorAction SilentlyContinue
        Remove-Item Env:PII_SHIELD_NO_OPEN -ErrorAction SilentlyContinue
        if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
    }

    & $Compiler "/DAppVersion=$appVersion" 'installer/PIIShield.iss'
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup 설치 파일 생성 실패' }

    $outExe = Join-Path $PSScriptRoot "dist/PIIShield-Setup-$appVersion-x64.exe"
    Write-Host "[build] 완료: $outExe"
} finally {
    Pop-Location
}
