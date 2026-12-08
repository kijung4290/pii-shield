"""
개인정보 PII 비식별화 로컬 웹 서버 (FastAPI)
- 기본 100% 로컬 처리 (127.0.0.1 바인딩, 외부 전송 없음, 디스크 미저장)
- Schift 오픈소스 한국어 AI 모델(schift-ko-pii) 및 선택적 Schift OCR API(/v1/run, task=pii) 지원
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from typing import Any, Dict, List, Optional, Union

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from file_processor import (
    ALL_SUPPORTED_EXTS,
    analyze_document,
    export_masked_file,
)
from ocr_engine import LOCAL_OCR
from pii_engine import (
    CATEGORY_META,
    DEFAULT_ENABLED_CATEGORIES,
    SCHIFT_AI,
    analyze_and_mask,
    restore_text,
)
from updates import UPDATER, VERSION

# PyInstaller 번들 실행 시에도 public 폴더 경로를 정확히 찾도록 처리
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")

app = FastAPI(title="PII 쉴드 · 개인정보 비식별화", version=VERSION)


@app.middleware("http")
async def _no_cache_middleware(request: Request, call_next):
    """자동 업데이트 직후 브라우저가 이전 버전 JS/CSS를 캐시하지 않도록 항상 최신 파일 전달"""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# 업로드 원본을 디스크에 남기지 않고 메모리 세션에만 임시 보관 (최대 10건, 30분 만료)
SESSION_TTL_SEC = 1800
MAX_SESSIONS = 10
_SESSIONS: Dict[str, Dict[str, Any]] = {}
_SESSION_LOCK = threading.Lock()


def _cleanup_sessions() -> None:
    now = time.time()
    expired = [sid for sid, item in _SESSIONS.items() if now - item["created_at"] > SESSION_TTL_SEC]
    for sid in expired:
        _SESSIONS.pop(sid, None)
    if len(_SESSIONS) > MAX_SESSIONS:
        oldest = sorted(_SESSIONS.items(), key=lambda kv: kv[1]["created_at"])[: len(_SESSIONS) - MAX_SESSIONS]
        for sid, _ in oldest:
            _SESSIONS.pop(sid, None)


def _save_session(
    filename: str,
    raw_bytes: bytes,
    last_result: Dict[str, Any],
    extracted_cache: Optional[Dict[str, Any]] = None,
) -> str:
    with _SESSION_LOCK:
        _cleanup_sessions()
        sid = uuid.uuid4().hex[:16]
        _SESSIONS[sid] = {
            "filename": filename,
            "raw_bytes": raw_bytes,
            "last_result": last_result,
            "extracted_cache": extracted_cache,
            "created_at": time.time(),
        }
        return sid


def _public_result(result: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _get_session(sid: str) -> Optional[Dict[str, Any]]:
    with _SESSION_LOCK:
        _cleanup_sessions()
        return _SESSIONS.get(sid)


def _delete_session(sid: str) -> bool:
    with _SESSION_LOCK:
        return _SESSIONS.pop(sid, None) is not None


# ── 요청 모델 ─────────────────────────────────────────────────────────────────

class TextAnalyzeRequest(BaseModel):
    text: str = Field(default="")
    engine: str = Field(default="fast")
    mode: str = Field(default="both")
    style: str = Field(default="tag")
    enabled_categories: Optional[List[str]] = None
    custom_terms: Optional[List[str]] = None
    allow_terms: Optional[List[str]] = None
    disabled_span_ids: Optional[List[Union[int, str]]] = None
    manual_spans: Optional[List[Dict[str, Any]]] = None


class SessionReanalyzeRequest(BaseModel):
    engine: str = Field(default="fast")
    mode: str = Field(default="both")
    style: str = Field(default="tag")
    enabled_categories: Optional[List[str]] = None
    custom_terms: Optional[List[str]] = None
    allow_terms: Optional[List[str]] = None
    disabled_span_ids: Optional[List[Union[int, str]]] = None
    manual_spans: Optional[List[Dict[str, Any]]] = None
    manual_boxes: Optional[List[Dict[str, Any]]] = None


class RestoreRequest(BaseModel):
    masked_text: str
    mapping: List[Dict[str, str]]


# ── 예시 샘플 (가상 데이터 — 실제 이용자 정보 없음) ─────────────────────────────

SAMPLES = [
    {
        "id": "counsel",
        "title": "상담일지 예시",
        "subtitle": "성명·주소·주민번호·연락처·계좌가 섞인 사례기록",
        "filename": "상담일지_가상예시.txt",
        "text": (
            "[사례관리 초기상담 기록지 (가상 예시)]\n"
            "상담일자: 2026-11-30\n"
            "성명: 김민수 (남, 74세)\n"
            "생년월일: 1952.04.18\n"
            "주민등록번호: 520418-1234567\n"
            "연락처: 010-2345-6789 / 자택: 033-742-9876\n"
            "이메일: minsu.kim@example.kr\n"
            "주소: 강원특별자치도 원주시 중앙로 123 한빛아파트 102동 504호\n"
            "보호자: 김지연 씨 (장녀, 010-8765-4321)\n"
            "지원금 지급계좌: 농협 302-1234-5678-91 (예금주: 김민수)\n\n"
            "상담내용:\n"
            "대상자 김민수 어르신은 최근 난방비 부담으로 어려움을 겪고 있어 긴급 에너지 지원을 신청함.\n"
            "장녀 김지연 님과 통화하여 서류 보완 일정을 안내하였으며, 추후 강원특별자치도 원주시 중앙로 123 한빛아파트 102동 504호로 가정방문 예정임."
        ),
    },
    {
        "id": "roster_csv",
        "title": "지원대상자 명단 CSV",
        "subtitle": "표 형태 명단의 열 제목 인식 마스킹 체험",
        "filename": "지원대상자_명단_가상.csv",
        "text": (
            "연번,성명,생년월일,연락처,주소,은행,계좌번호,비고\n"
            "1,박영희,1948-09-12,010-3344-5566,강원특별자치도 원주시 단구로 210 301호,국민,110-456-789012,독거노인\n"
            "2,이철수,1961-02-27,010-7788-9900,강원특별자치도 원주시 무실본동길 45,신한,110-222-333444,기초수급\n"
            "3,최서연,1985-11-05,010-1212-3434,강원특별자치도 원주시 판부면 서곡길 18,우리,1002-123-456789,한부모가구\n"
        ),
    },
    {
        "id": "notice_json",
        "title": "연동 데이터 JSON",
        "subtitle": "JSON 구조는 유지하고 개인정보 값만 마스킹",
        "filename": "신청접수_가상.json",
        "text": json.dumps(
            {
                "application_id": "APP-2026-0041",
                "applicant": {
                    "name": "정하늘",
                    "rrn": "880715-2345678",
                    "phone": "010-5555-6666",
                    "email": "haneul.jung@example.com",
                    "address": "강원특별자치도 원주시 봉산로 88 2층",
                },
                "bank": {
                    "bank_name": "하나은행",
                    "account": "214-910234-56707",
                    "card_backup": "4532-1234-5678-9012",
                },
                "memo": "신청인 정하늘 님 서류 확인 완료. 사업자등록번호: 123-45-67890",
            },
            ensure_ascii=False,
            indent=2,
        ),
    },
]


# ── API 엔드포인트 ────────────────────────────────────────────────────────────

@app.get("/api/status")
def api_status() -> Dict[str, Any]:
    return {
        "ok": True,
        "version": VERSION,
        "local_only_default": True,
        "categories": CATEGORY_META,
        "supported_extensions": sorted(ALL_SUPPORTED_EXTS),
        "schift_ai": SCHIFT_AI.status(),
        "local_ocr": LOCAL_OCR.status(),
        "updater": UPDATER.snapshot(),
        "active_sessions": len(_SESSIONS),
        "pricing_reference": {
            "source": "https://schift.io/pricing/",
            "local_free": {"per_page": 0, "note": "내 PC 로컬 처리 · 무료 한국어 OCR 포함 · 외부 전송 없음"},
            "schift_share_pii": {"per_page": 15, "batch_per_page": 12, "daily_free_krw": 500},
            "schift_private_pii": {"per_page": 55, "batch_per_page": 44, "daily_free_krw": 0},
        },
    }


@app.get("/api/update/status")
def api_update_status() -> Dict[str, Any]:
    return UPDATER.snapshot()


@app.post("/api/update/check")
def api_update_check() -> Dict[str, Any]:
    return UPDATER.check_now(silent=False)


@app.post("/api/update/install")
def api_update_install() -> Dict[str, Any]:
    try:
        return UPDATER.start_install()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/samples")
def api_samples() -> Dict[str, Any]:
    return {"samples": SAMPLES}


@app.post("/api/ai/warmup")
def api_ai_warmup() -> Dict[str, Any]:
    """Schift 오픈소스 한국어 PII 모델(schift-ko-pii)을 로드/준비한다."""
    if not SCHIFT_AI.check_package():
        raise HTTPException(
            status_code=400,
            detail="schift-ko-pii 패키지가 설치되어 있지 않습니다. 터미널에서 pip install schift-ko-pii를 실행해 주세요.",
        )
    ok = SCHIFT_AI.ensure_loaded()
    return {"ok": ok, "schift_ai": SCHIFT_AI.status()}


@app.post("/api/analyze/text")
def api_analyze_text(req: TextAnalyzeRequest) -> Dict[str, Any]:
    result = analyze_and_mask(
        text=req.text,
        engine=req.engine,
        mode=req.mode,
        style=req.style,
        enabled_categories=req.enabled_categories,
        custom_terms=req.custom_terms,
        allow_terms=req.allow_terms,
        disabled_span_ids=req.disabled_span_ids,
        manual_spans=req.manual_spans,
    )
    return result


@app.post("/api/analyze/file")
async def api_analyze_file(
    file: UploadFile = File(...),
    engine: str = Form("fast"),
    mode: str = Form("both"),
    style: str = Form("tag"),
    enabled_categories: str = Form(""),
    custom_terms: str = Form(""),
    allow_terms: str = Form(""),
    schift_api_key: str = Form(""),
    schift_api_privacy: str = Form("private"),
) -> Dict[str, Any]:
    filename = file.filename or "uploaded.txt"
    raw_bytes = await file.read()
    if len(raw_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="파일 크기는 최대 25MB까지 지원합니다.")

    cats = [c for c in enabled_categories.split(",") if c.strip()] if enabled_categories else DEFAULT_ENABLED_CATEGORIES
    customs = [t.strip() for t in custom_terms.replace("\n", ",").split(",") if t.strip()] if custom_terms else []
    allows = [t.strip() for t in allow_terms.replace("\n", ",").split(",") if t.strip()] if allow_terms else []

    # 선택 옵션: 사용자가 명시적으로 Schift 클라우드 API를 고르고 키를 입력한 경우
    if engine == "schift_api":
        if not schift_api_key.strip():
            raise HTTPException(status_code=400, detail="Schift 클라우드 API 모드를 사용하려면 sk-ocr-... API 키를 입력해 주세요.")
        return await _call_schift_cloud_api(
            filename=filename,
            raw_bytes=raw_bytes,
            api_key=schift_api_key.strip(),
            mode=mode,
            privacy_mode=schift_api_privacy,
            style=style,
            enabled_categories=cats,
            custom_terms=customs,
            allow_terms=allows,
        )

    try:
        result = analyze_document(
            filename=filename,
            raw_bytes=raw_bytes,
            engine=engine,
            mode=mode,
            style=style,
            enabled_categories=cats,
            custom_terms=customs,
            allow_terms=allows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"파일 분석 중 오류가 발생했습니다: {exc}") from exc

    extracted_cache = result.get("_extracted")
    sid = _save_session(filename, raw_bytes, result, extracted_cache=extracted_cache)
    public = _public_result(result)
    public["session_id"] = sid
    return public


@app.post("/api/session/{session_id}/reanalyze")
def api_reanalyze_session(session_id: str, req: SessionReanalyzeRequest) -> Dict[str, Any]:
    sess = _get_session(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="세션이 만료되었거나 존재하지 않습니다. 파일을 다시 올려 주세요.")
    result = analyze_document(
        filename=sess["filename"],
        raw_bytes=sess["raw_bytes"],
        engine=req.engine,
        mode=req.mode,
        style=req.style,
        enabled_categories=req.enabled_categories,
        custom_terms=req.custom_terms,
        allow_terms=req.allow_terms,
        disabled_span_ids=req.disabled_span_ids,
        extracted_cache=sess.get("extracted_cache"),
        manual_spans=req.manual_spans,
        manual_boxes=req.manual_boxes,
    )
    sess["last_result"] = result
    public = _public_result(result)
    public["session_id"] = session_id
    return public


@app.post("/api/session/{session_id}/export")
def api_export_session(session_id: str, req: SessionReanalyzeRequest) -> Response:
    sess = _get_session(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="세션이 만료되었습니다. 파일을 다시 올려 주세요.")
    result = analyze_document(
        filename=sess["filename"],
        raw_bytes=sess["raw_bytes"],
        engine=req.engine,
        mode=req.mode,
        style=req.style,
        enabled_categories=req.enabled_categories,
        custom_terms=req.custom_terms,
        allow_terms=req.allow_terms,
        disabled_span_ids=req.disabled_span_ids,
        extracted_cache=sess.get("extracted_cache"),
        manual_spans=req.manual_spans,
        manual_boxes=req.manual_boxes,
    )
    sess["last_result"] = result
    file_bytes, out_name, media_type = export_masked_file(sess["filename"], sess["raw_bytes"], result)
    quoted = urllib.parse.quote(out_name)
    return Response(
        content=file_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@app.delete("/api/session/{session_id}")
def api_delete_session(session_id: str) -> Dict[str, Any]:
    removed = _delete_session(session_id)
    return {"ok": True, "removed": removed}


@app.post("/api/restore")
def api_restore(req: RestoreRequest) -> Dict[str, Any]:
    restored = restore_text(req.masked_text, req.mapping)
    return {"restored_text": restored}


async def _call_schift_cloud_api(
    filename: str,
    raw_bytes: bytes,
    api_key: str,
    mode: str,
    privacy_mode: str,
    style: str,
    enabled_categories: List[str],
    custom_terms: List[str],
    allow_terms: List[str],
) -> Dict[str, Any]:
    """
    사용자가 API 키를 입력해 명시적으로 요청한 경우에만 https://schift.io/v1/run (task=pii) 호출
    """
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Schift OCR API는 PNG, JPEG, WebP, PDF 파일만 지원합니다. 일반 문서(XLSX·DOCX·HWPX·TXT)는 로컬 엔진을 사용해 주세요.",
        )

    data_fields = {
        "task": "pii",
        "pii_mode": mode if mode in ("redact", "show", "both") else "both",
        "mode": "private" if privacy_mode == "private" else "share",
    }
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "https://schift.io/v1/run",
                headers={"Authorization": f"Bearer {api_key}"},
                data=data_fields,
                files={"file": (filename, raw_bytes)},
            )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Schift API 연결 실패: {exc}") from exc

    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=f"Schift API 오류({resp.status_code}): {resp.text[:300]}")

    payload = resp.json()
    res_block = payload.get("result") or {}
    # Schift API 응답 구조를 UI 공통 포맷으로 정규화
    md_text = res_block.get("markdown") or res_block.get("text") or res_block.get("redacted") or ""
    raw_entities = res_block.get("entities") or res_block.get("pii") or []

    if md_text and not raw_entities:
        # 텍스트 결과에 로컬 탐지도 보완 적용해 하이라이트/매핑표 제공
        local_enriched = analyze_and_mask(
            text=md_text,
            engine="fast",
            mode=mode,
            style=style,
            enabled_categories=enabled_categories,
            custom_terms=custom_terms,
            allow_terms=allow_terms,
        )
        local_enriched["engine_requested"] = "schift_api"
        local_enriched["engine_used"] = "schift_api"
        local_enriched["schift_usage"] = payload.get("usage")
        local_enriched["file_meta"] = {
            "filename": filename,
            "ext": ext,
            "size_bytes": len(raw_bytes),
            "pages": (payload.get("usage") or {}).get("pages", 1),
            "can_export_native": False,
            "is_image": ext != ".pdf",
            "pdf_previews": [],
        }
        return local_enriched

    return {
        "engine_requested": "schift_api",
        "engine_used": "schift_api",
        "engine_notice": None,
        "mode": mode,
        "style": style,
        "original_text": md_text,
        "masked_text": res_block.get("redacted") or md_text,
        "entities": raw_entities,
        "mapping": [],
        "summary": {
            "total_detected": len(raw_entities),
            "active_masked": len(raw_entities),
            "excluded": 0,
            "by_category": {},
        },
        "schift_usage": payload.get("usage"),
        "file_meta": {
            "filename": filename,
            "ext": ext,
            "size_bytes": len(raw_bytes),
            "pages": (payload.get("usage") or {}).get("pages", 1),
            "can_export_native": False,
            "is_image": ext != ".pdf",
            "pdf_previews": [],
        },
    }


# 정적 파일 서빙
app.mount("/static", StaticFiles(directory=PUBLIC_DIR), name="static")


@app.get("/")
def serve_index() -> HTMLResponse:
    with open(os.path.join(PUBLIC_DIR, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    # 버전 쿼리를 동적으로 주입해 업데이트 즉시 브라우저 캐시 무효화
    html = html.replace("/static/styles.css", f"/static/styles.css?v={VERSION}")
    html = html.replace("/static/app.js", f"/static/app.js?v={VERSION}")
    return HTMLResponse(
        content=html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="개인정보 PII 비식별화 로컬 웹앱")
    parser.add_argument("--host", default="127.0.0.1", help="바인딩 호스트 (기본: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8790, help="포트 번호 (기본: 8790)")
    parser.add_argument("--open", action="store_true", help="실행 시 브라우저 자동 열기")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    UPDATER.start_background_polling(interval_sec=600)
    if args.open:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    print(f"[PII 쉴드] 로컬 서버 시작: {url} (종료: Ctrl+C)")
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        loop="asyncio",
        http="h11",
        ws="none",
        log_level="warning",
    )


if __name__ == "__main__":
    main()
