"""
PII 쉴드 · GitHub Releases 실시간 자동 업데이트 모듈
- GitHub 저장소(kijung4290/pii-shield)의 최신 릴리스를 주기적(10분) 또는 수동으로 확인
- 설치형 EXE(frozen) 실행 시: PIIShield-Setup-{version}-x64.exe를 SHA-256 검증 후 무음 업데이트·재시작
- 소스/로컬 실행 시: 최신 버전 정보 및 릴리스 페이지·원클릭 다운로드 링크 안내
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "1.0.2"
REPOSITORY = os.environ.get("PII_SHIELD_REPO", "kijung4290/pii-shield")
API_BASE = f"https://api.github.com/repos/{REPOSITORY}"
SITE_BASE = f"https://github.com/{REPOSITORY}"
MAX_INSTALLER_BYTES = 350 * 1024 * 1024
RELEASE_HOSTS = {
    "github.com",
    "api.github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
}


class _GitHubOnlyRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.hostname not in RELEASE_HOSTS or parsed.username or parsed.password:
            raise ValueError("GitHub 외부 주소로의 리다이렉트를 보안상 차단했습니다.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = build_opener(_GitHubOnlyRedirect())


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    html_url: str
    asset_name: Optional[str]
    download_url: Optional[str]
    size: int
    digest: Optional[str]
    notes: str


def version_tuple(tag: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})", (tag or "").strip())
    if match is None:
        raise ValueError(f"지원하지 않는 버전 형식입니다: {tag}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _gh_request(url: str, accept: str) -> Request:
    headers = {
        "User-Agent": f"PIIShield-Updater/{VERSION}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("PII_SHIELD_GH_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return Request(url, headers=headers)


def parse_release_payload(payload: Dict[str, Any], current_version: str = VERSION) -> Optional[ReleaseInfo]:
    tag = str(payload.get("tag_name") or "").strip()
    if not tag or payload.get("draft") or payload.get("prerelease"):
        return None
    if version_tuple(tag) <= version_tuple(current_version):
        return None

    ver = tag.removeprefix("v")
    expected_name = f"PIIShield-Setup-{ver}-x64.exe"
    expected_url = f"{SITE_BASE}/releases/download/{tag}/{expected_name}"
    html_url = str(payload.get("html_url") or f"{SITE_BASE}/releases/tag/{tag}")
    notes = str(payload.get("body") or "").strip()[:1200]

    for asset in payload.get("assets") or []:
        name = asset.get("name")
        dl = asset.get("browser_download_url")
        size = asset.get("size")
        digest = str(asset.get("digest") or "")
        if (
            name == expected_name
            and dl == expected_url
            and isinstance(size, int)
            and 0 < size <= MAX_INSTALLER_BYTES
        ):
            sha256 = digest[7:] if re.fullmatch(r"sha256:[a-f0-9]{64}", digest) else None
            return ReleaseInfo(
                version=ver,
                tag=tag,
                html_url=html_url,
                asset_name=expected_name,
                download_url=dl,
                size=size,
                digest=sha256,
                notes=notes,
            )

    return ReleaseInfo(
        version=ver,
        tag=tag,
        html_url=html_url,
        asset_name=None,
        download_url=None,
        size=0,
        digest=None,
        notes=notes,
    )


def fetch_latest_release(current_version: str = VERSION) -> Optional[ReleaseInfo]:
    try:
        with _OPENER.open(_gh_request(f"{API_BASE}/releases/latest", "application/vnd.github+json"), timeout=12) as resp:
            data = resp.read(1024 * 1024)
        return parse_release_payload(json.loads(data.decode("utf-8")), current_version)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise RuntimeError(f"GitHub 릴리스 조회 실패 (HTTP {exc.code})") from exc
    except URLError as exc:
        raise RuntimeError(f"네트워크 연결 실패: {exc.reason}") from exc


def download_installer(release: ReleaseInfo, on_progress=None) -> Path:
    if not release.download_url or not release.size:
        raise ValueError("해당 릴리스에 Windows 설치 파일(.exe)이 포함되어 있지 않습니다.")

    fd, tmp_name = tempfile.mkstemp(prefix=f"PIIShield-{release.version}-", suffix=".exe")
    path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as dst, _OPENER.open(
            _gh_request(release.download_url, "application/octet-stream"), timeout=60
        ) as src:
            written = 0
            last_pct = -1
            while True:
                chunk = src.read(256 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > release.size:
                    raise ValueError("다운로드 크기가 릴리스 정보와 일치하지 않습니다.")
                dst.write(chunk)
                pct = int(written * 100 / release.size)
                if on_progress and pct != last_pct:
                    on_progress(pct)
                    last_pct = pct

        if path.stat().st_size != release.size:
            raise ValueError("설치 파일 크기가 일치하지 않습니다.")
        if release.digest:
            with path.open("rb") as f:
                actual = hashlib.file_digest(f, "sha256").hexdigest()
            if actual != release.digest:
                raise ValueError("설치 파일의 SHA-256 무결성 검증에 실패했습니다.")
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def launch_silent_update(installer_path: Path) -> None:
    args = [str(installer_path), "/SILENT", "/NORESTART", "/PIISHIELDUPDATE=1"]
    bundle = getattr(sys, "_MEIPASS", None)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if bundle:
        folder = Path(sys.executable).resolve().parent
        if (folder / "unins000.exe").exists():
            args.append(f"/DIR={folder}")
        path_parts = env.get("PATH", "").split(os.pathsep)
        env["PATH"] = os.pathsep.join(
            p for p in path_parts if p and not Path(p).is_relative_to(bundle)
        )
        try:
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        except Exception:
            pass
    try:
        subprocess.Popen(args, env=env, close_fds=True)
    finally:
        if bundle:
            try:
                ctypes.windll.kernel32.SetDllDirectoryW(ctypes.c_wchar_p(bundle))
            except Exception:
                pass


class UpdateManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {
            "current_version": VERSION,
            "repository": REPOSITORY,
            "repo_url": SITE_BASE,
            "is_installed_exe": bool(getattr(sys, "frozen", False)),
            "checking": False,
            "downloading": False,
            "progress": 0,
            "update_available": False,
            "latest_version": None,
            "release_url": None,
            "notes": "",
            "last_checked": None,
            "error": None,
            "status_text": "최신 버전 확인 전",
        }
        self._latest_release: Optional[ReleaseInfo] = None
        self._bg_started = False

    def start_background_polling(self, interval_sec: int = 600) -> None:
        if self._bg_started:
            return
        self._bg_started = True

        def loop() -> None:
            time.sleep(3.0)
            while True:
                try:
                    self.check_now(silent=True)
                except Exception:
                    pass
                time.sleep(interval_sec)

        threading.Thread(target=loop, daemon=True, name="pii-shield-updater").start()

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.state)

    def check_now(self, silent: bool = False) -> Dict[str, Any]:
        with self._lock:
            if self.state["checking"] or self.state["downloading"]:
                return dict(self.state)
            self.state["checking"] = True
            self.state["error"] = None
            self.state["status_text"] = "GitHub 최신 버전 확인 중…"

        try:
            rel = fetch_latest_release(VERSION)
            with self._lock:
                self._latest_release = rel
                self.state["checking"] = False
                self.state["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
                if rel is not None:
                    self.state["update_available"] = True
                    self.state["latest_version"] = rel.version
                    self.state["release_url"] = rel.html_url
                    self.state["notes"] = rel.notes
                    self.state["can_auto_install"] = bool(rel.download_url)
                    self.state["status_text"] = f"새 버전 v{rel.version} 사용 가능"
                else:
                    self.state["update_available"] = False
                    self.state["latest_version"] = VERSION
                    self.state["can_auto_install"] = False
                    self.state["status_text"] = f"최신 버전(v{VERSION}) 사용 중"
        except Exception as exc:
            with self._lock:
                self.state["checking"] = False
                self.state["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self.state["error"] = None if silent else str(exc)
                self.state["status_text"] = f"v{VERSION} (GitHub 릴리스 대기 중)"
        return self.snapshot()

    def start_install(self) -> Dict[str, Any]:
        with self._lock:
            rel = self._latest_release
            if not rel or not rel.download_url:
                raise ValueError("설치할 새 릴리스 파일이 없습니다. 먼저 업데이트를 확인해 주세요.")
            if self.state["downloading"]:
                return dict(self.state)
            self.state["downloading"] = True
            self.state["progress"] = 0
            self.state["error"] = None
            self.state["status_text"] = f"v{rel.version} 설치 파일 내려받는 중…"

        def worker() -> None:
            try:
                def on_prog(pct: int) -> None:
                    with self._lock:
                        self.state["progress"] = pct
                        self.state["status_text"] = f"v{rel.version} 내려받는 중… {pct}%"

                installer = download_installer(rel, on_progress=on_prog)
                with self._lock:
                    self.state["progress"] = 100
                    self.state["status_text"] = f"v{rel.version} 설치 시작 중… 곧 앱이 재시작됩니다."
                launch_silent_update(installer)
                # 잠시 응답을 보낼 시간을 준 뒤 현재 프로세스 종료하여 설치기가 덮어쓸 수 있게 함
                time.sleep(1.5)
                os._exit(0)
            except Exception as exc:
                with self._lock:
                    self.state["downloading"] = False
                    self.state["error"] = str(exc)
                    self.state["status_text"] = f"업데이트 실패: {exc}"

        threading.Thread(target=worker, daemon=True, name="pii-shield-installer").start()
        return self.snapshot()


UPDATER = UpdateManager()
