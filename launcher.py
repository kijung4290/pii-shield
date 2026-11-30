"""
PII 쉴드 · Windows 데스크톱 설치형 실행 진입점 (PyInstaller EXE용)
- 이미 로컬 서버(127.0.0.1:8790)가 실행 중이면 새 앱 창만 열고 즉시 종료 (중복 실행 방지)
- Edge/Chrome 앱 창(--app=)으로 열어 네이티브 Windows 프로그램처럼 동작
- 시작 시 GitHub Releases 실시간 자동 업데이트 확인 활성화
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from server import app
from updates import UPDATER

HOST = "127.0.0.1"
PORT = int(os.environ.get("PII_SHIELD_PORT", "8790"))
URL = f"http://{HOST}:{PORT}"


def _is_server_alive() -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/api/status", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _open_app_window(url: str) -> None:
    """Edge 또는 Chrome의 앱 모드(--app=)로 깔끔한 독립 창을 띄우고, 없으면 기본 브라우저로 연다."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        shutil.which("msedge") or "",
        shutil.which("chrome") or "",
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}"], close_fds=True)
                return
            except Exception:
                continue
    webbrowser.open(url)


def _acquire_windows_mutex() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, "PIIShieldDesktopAppMutex")
    except Exception:
        pass


def main() -> None:
    no_open = os.environ.get("PII_SHIELD_NO_OPEN", "") == "1"
    if _is_server_alive():
        if not no_open:
            _open_app_window(URL)
        return

    _acquire_windows_mutex()
    UPDATER.start_background_polling(interval_sec=600)

    if not no_open:
        def open_when_ready() -> None:
            for _ in range(40):
                if _is_server_alive():
                    _open_app_window(URL)
                    return
                time.sleep(0.15)
            _open_app_window(URL)

        threading.Thread(target=open_when_ready, daemon=True).start()

    # WebSocket 미사용: PyInstaller 번들에서 websockets/httptools 누락 오류를 원천 차단
    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        loop="asyncio",
        http="h11",
        ws="none",
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
