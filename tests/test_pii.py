"""
개인정보 PII 처리기 자동화 검증 테스트
- 규칙 엔진 정확도 및 4종 마스킹 스타일 / 역치환 복원
- TXT, JSON, CSV, XLSX, DOCX, HWPX, PDF(영구 리덕션) 파일 입출력
- FastAPI 엔드포인트 통합 검증
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # type: ignore

from file_processor import analyze_document, export_masked_file
from pii_engine import analyze_and_mask, restore_text
from server import app


class TestPiiEngine(unittest.TestCase):
    def test_korean_counseling_record_detection_and_restore(self) -> None:
        sample = (
            "성명: 김민수 (남, 74세)\n"
            "생년월일: 1952.04.18\n"
            "주민등록번호: 520418-1234567\n"
            "연락처: 010-2345-6789\n"
            "이메일: minsu.kim@example.kr\n"
            "주소: 강원특별자치도 원주시 중앙로 123 한빛아파트 102동 504호\n"
            "계좌번호: 농협 302-1234-5678-91\n"
            "보호자: 김지연 씨 / 장녀 김지연 님과 통화함"
        )
        res = analyze_and_mask(sample, engine="fast", mode="both", style="tag")
        masked = res["masked_text"]

        for secret in ("김민수", "1952.04.18", "520418-1234567", "010-2345-6789", "minsu.kim@example.kr", "302-1234-5678-91", "김지연"):
            self.assertNotIn(secret, masked, f"'{secret}' 이(가) 마스킹되지 않았습니다: {masked}")
        self.assertNotIn("[생년월일1]8", masked)
        self.assertNotIn("한빛아파트 102동 504호", masked)

        # 역치환 복원 검증
        restored = restore_text(masked, res["mapping"])
        self.assertEqual(restored, sample)

    def test_unmask_survives_a_later_manual_mask(self) -> None:
        # 회귀 방지: 가림 취소를 목록 순번으로 기억하면, 앞쪽에 직접 가리기를 추가했을 때
        # 취소가 다른 항목(주소)으로 옮겨 가 주소가 그대로 노출됐다.
        from server import SAMPLES

        note = next(s for s in SAMPLES if s["id"] == "counsel")["text"] + "\n작성자: 이서준 사회복지사"
        first = analyze_and_mask(note)
        staff = next(e for e in first["entities"] if e["text"] == "이서준")
        start = note.index("난방비 부담")
        second = analyze_and_mask(
            note,
            disabled_span_ids=[staff["id"]],
            manual_spans=[{"start": start, "end": start + len("난방비 부담"), "category": "custom"}],
        )
        masked = second["masked_text"]
        self.assertIn("작성자: 이서준", masked)
        self.assertNotIn("중앙로 123", masked)
        self.assertEqual(second["summary"]["excluded"], 1)

    def test_styles_and_allow_custom_terms(self) -> None:
        text = "성명: 박영희, 전화: 010-9999-8888, 기관: 원주희망센터"
        res_partial = analyze_and_mask(
            text,
            style="partial",
            custom_terms=["원주희망센터"],
            allow_terms=["010-9999-8888"],
        )
        self.assertIn("박*희", res_partial["masked_text"])
        self.assertIn("010-9999-8888", res_partial["masked_text"])  # allow_terms 제외 확인
        self.assertNotIn("원주희망센터", res_partial["masked_text"])  # custom_terms 마스킹 확인

        res_circle = analyze_and_mask(text, style="circle")
        self.assertIn("○○○", res_circle["masked_text"])

    def test_csv_column_aware_and_export(self) -> None:
        csv_text = "연번,성명,연락처,주소\n1,이철수,010-1111-2222,강원특별자치도 원주시 단구로 10\n"
        raw = csv_text.encode("utf-8")
        res = analyze_document("명단.csv", raw, style="tag")
        self.assertNotIn("이철수", res["masked_text"])
        self.assertNotIn("010-1111-2222", res["masked_text"])

        out_bytes, out_name, _ = export_masked_file("명단.csv", raw, res)
        self.assertEqual(out_name, "명단_masked.csv")
        decoded = out_bytes.decode("utf-8-sig")
        self.assertNotIn("이철수", decoded)
        self.assertIn("연번,성명,연락처,주소", decoded)

    def test_json_preserves_valid_structure(self) -> None:
        obj = {"name": "정하늘", "phone": "010-5555-6666", "memo": "신청인 정하늘 확인"}
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        res = analyze_document("data.json", raw, style="tag")
        out_bytes, _, _ = export_masked_file("data.json", raw, res)
        parsed = json.loads(out_bytes.decode("utf-8"))
        self.assertNotIn("010-5555-6666", parsed["phone"])
        self.assertNotIn("정하늘", parsed["memo"])

    def test_xlsx_export(self) -> None:
        import openpyxl  # type: ignore

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "대상자"
        ws.append(["성명", "연락처", "비고"])
        ws.append(["최서연", "010-7777-8888", "방문완료"])
        buf = io.BytesIO()
        wb.save(buf)
        raw = buf.getvalue()

        res = analyze_document("roster.xlsx", raw, style="tag")
        out_bytes, out_name, _ = export_masked_file("roster.xlsx", raw, res)
        self.assertEqual(out_name, "roster_masked.xlsx")

        wb2 = openpyxl.load_workbook(io.BytesIO(out_bytes))
        ws2 = wb2["대상자"]
        self.assertEqual(ws2["A1"].value, "성명")
        self.assertNotEqual(ws2["A2"].value, "최서연")
        self.assertNotEqual(ws2["B2"].value, "010-7777-8888")
        self.assertEqual(ws2["C2"].value, "방문완료")

    def test_docx_export(self) -> None:
        import docx  # type: ignore

        d = docx.Document()
        d.add_paragraph("성명: 홍길동 / 연락처: 010-1234-5678")
        buf = io.BytesIO()
        d.save(buf)
        raw = buf.getvalue()

        res = analyze_document("memo.docx", raw, style="circle")
        out_bytes, out_name, _ = export_masked_file("memo.docx", raw, res)
        self.assertEqual(out_name, "memo_masked.docx")

        d2 = docx.Document(io.BytesIO(out_bytes))
        body = "\n".join(p.text for p in d2.paragraphs)
        self.assertNotIn("홍길동", body)
        self.assertNotIn("010-1234-5678", body)

    def test_hwpx_export(self) -> None:
        xml_content = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
            'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
            "<hp:p><hp:run><hp:t>성명: 강하늘, 연락처: 010-4444-5555</hp:t></hp:run></hp:p>"
            "</hs:sec>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Contents/section0.xml", xml_content)
        raw = buf.getvalue()

        res = analyze_document("report.hwpx", raw, style="tag")
        out_bytes, out_name, _ = export_masked_file("report.hwpx", raw, res)
        self.assertEqual(out_name, "report_masked.hwpx")

        with zipfile.ZipFile(io.BytesIO(out_bytes), "r") as zf2:
            sec = zf2.read("Contents/section0.xml").decode("utf-8")
            self.assertNotIn("강하늘", sec)
            self.assertNotIn("010-4444-5555", sec)

    def test_pdf_true_redaction(self) -> None:
        import fitz  # type: ignore

        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 90), "Phone: 010-8888-9999", fontsize=14)
        page.insert_text((72, 120), "Email: secret.user@example.com", fontsize=14)
        page.insert_text((72, 150), "RRN: 900101-1234567", fontsize=14)
        raw = doc.tobytes()
        doc.close()

        res = analyze_document("case.pdf", raw, style="tag")
        self.assertTrue(len(res["file_meta"]["pdf_previews"]) == 1)

        out_bytes, out_name, media = export_masked_file("case.pdf", raw, res)
        self.assertEqual(out_name, "case_masked.pdf")
        self.assertEqual(media, "application/pdf")

        # 실제 텍스트 레이어에서 원본 PII가 영구 삭제되었는지 검증
        redacted_doc = fitz.open(stream=out_bytes, filetype="pdf")
        extracted = redacted_doc[0].get_text("text")
        redacted_doc.close()
        self.assertNotIn("010-8888-9999", extracted)
        self.assertNotIn("secret.user@example.com", extracted)
        self.assertNotIn("900101-1234567", extracted)

    def test_image_local_ocr_and_redaction(self) -> None:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
        from ocr_engine import ocr_image_bytes

        img = Image.new("RGB", (900, 360), "white")
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(r"C:\Windows\Fonts\malgun.ttf", 28)
        for idx, ln in enumerate(
            [
                "사례관리 신청서 (가상 예시)",
                "성명: 김민수",
                "주민등록번호: 520418-1234567",
                "연락처: 010-2345-6789",
                "주소: 강원특별자치도 원주시 중앙로 123",
            ]
        ):
            draw.text((40, 30 + idx * 58), ln, fill="black", font=font)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        raw = buf.getvalue()

        res = analyze_document("신청서_스캔.png", raw, style="tag")
        self.assertTrue(res["file_meta"]["local_ocr_used"])
        self.assertEqual(len(res["file_meta"]["pdf_previews"]), 1)
        self.assertNotIn("520418-1234567", res["masked_text"])
        self.assertNotIn("010-2345-6789", res["masked_text"])
        self.assertNotIn("김민수", res["masked_text"])

        out_bytes, out_name, media = export_masked_file("신청서_스캔.png", raw, res)
        self.assertEqual(out_name, "신청서_스캔_masked.png")
        self.assertEqual(media, "image/png")

        # 마스킹된 이미지를 다시 OCR했을 때 원본 개인정보가 읽히지 않아야 함
        re_ocr = ocr_image_bytes(out_bytes)["text"]
        self.assertNotIn("520418-1234567", re_ocr)
        self.assertNotIn("010-2345-6789", re_ocr)
        self.assertNotIn("김민수", re_ocr)

    def test_scanned_pdf_local_ocr_and_redaction(self) -> None:
        import fitz  # type: ignore
        from PIL import Image, ImageDraw, ImageFont  # type: ignore

        img = Image.new("RGB", (800, 260), "white")
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(r"C:\Windows\Fonts\malgun.ttf", 26)
        draw.text((40, 40), "성명: 박영희", fill="black", font=font)
        draw.text((40, 100), "연락처: 010-7777-8888", fill="black", font=font)
        draw.text((40, 160), "주민등록번호: 800505-2345678", fill="black", font=font)
        ibuf = io.BytesIO()
        img.save(ibuf, format="PNG")

        doc = fitz.open()
        page = doc.new_page(width=595, height=300)
        page.insert_image(fitz.Rect(20, 20, 575, 210), stream=ibuf.getvalue())
        raw_pdf = doc.tobytes()
        doc.close()

        res = analyze_document("scanned_form.pdf", raw_pdf, style="tag")
        self.assertTrue(res["file_meta"]["is_scanned_pdf"])
        self.assertTrue(res["file_meta"]["local_ocr_used"])
        self.assertNotIn("010-7777-8888", res["masked_text"])
        self.assertNotIn("800505-2345678", res["masked_text"])

        out_bytes, out_name, media = export_masked_file("scanned_form.pdf", raw_pdf, res)
        self.assertEqual(out_name, "scanned_form_masked.pdf")
        self.assertEqual(media, "application/pdf")
        self.assertGreater(len(out_bytes), 500)

    def test_fastapi_endpoints(self) -> None:
        client = TestClient(app)

        r_status = client.get("/api/status")
        self.assertEqual(r_status.status_code, 200)
        self.assertTrue(r_status.json()["local_only_default"])

        r_text = client.post(
            "/api/analyze/text",
            json={"text": "신청인: 김민수 / 010-1234-5678", "mode": "both", "style": "tag"},
        )
        self.assertEqual(r_text.status_code, 200)
        payload = r_text.json()
        self.assertEqual(payload["summary"]["active_masked"], 2)

        # 파일 업로드 -> 내보내기 -> 세션 삭제
        r_file = client.post(
            "/api/analyze/file",
            files={"file": ("sample.csv", "성명,전화번호\n홍길동,010-1122-3344\n".encode("utf-8"), "text/csv")},
            data={"engine": "fast", "mode": "both", "style": "tag"},
        )
        self.assertEqual(r_file.status_code, 200)
        sid = r_file.json()["session_id"]

        r_export = client.post(f"/api/session/{sid}/export", json={"style": "circle"})
        self.assertEqual(r_export.status_code, 200)
        self.assertNotIn("홍길동", r_export.content.decode("utf-8-sig"))

        r_del = client.delete(f"/api/session/{sid}")
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(r_del.json()["removed"])

    def test_manual_spans_and_manual_boxes(self) -> None:
        from PIL import Image  # type: ignore
        from ocr_engine import redact_image_bytes

        text = "상담 메모: 한빛어린이집 원장님과 통화함"
        start = text.index("한빛어린이집")
        end = start + len("한빛어린이집")
        res = analyze_and_mask(
            text,
            style="tag",
            manual_spans=[{"start": start, "end": end, "category": "custom", "replacement": "[비공개기관]"}],
        )
        self.assertNotIn("한빛어린이집", res["masked_text"])
        self.assertIn("[비공개기관]", res["masked_text"])
        self.assertEqual(res["entities"][0]["source"], "manual")

        # 이미지 수동 박스 픽셀 적용 검증
        white = Image.new("RGB", (200, 100), (255, 255, 255))
        buf = io.BytesIO()
        white.save(buf, format="PNG")
        out_png = redact_image_bytes(
            buf.getvalue(),
            [],
            [],
            output_ext=".png",
            manual_boxes=[{"page": 1, "x0": 0.2, "y0": 0.2, "x1": 0.6, "y1": 0.6}],
        )
        red = Image.open(io.BytesIO(out_png)).convert("RGB")
        # 박스 내부(80, 40)는 네이비(#122144), 외부(10, 10)는 흰색 유지
        self.assertEqual(red.getpixel((80, 40)), (18, 33, 68))
        self.assertEqual(red.getpixel((10, 10)), (255, 255, 255))

    def test_updater_release_parsing(self) -> None:
        from updates import SITE_BASE, parse_release_payload

        sha = "a" * 64
        payload = {
            "tag_name": "v1.1.0",
            "draft": False,
            "prerelease": False,
            "html_url": f"{SITE_BASE}/releases/tag/v1.1.0",
            "body": "OCR 개선",
            "assets": [
                {
                    "name": "PIIShield-Setup-1.1.0-x64.exe",
                    "browser_download_url": f"{SITE_BASE}/releases/download/v1.1.0/PIIShield-Setup-1.1.0-x64.exe",
                    "size": 1024 * 1024 * 50,
                    "digest": f"sha256:{sha}",
                }
            ],
        }
        rel = parse_release_payload(payload, current_version="1.0.0")
        self.assertIsNotNone(rel)
        self.assertEqual(rel.version, "1.1.0")
        self.assertEqual(rel.digest, sha)
        # 동일/이전 버전은 None
        self.assertIsNone(parse_release_payload(payload, current_version="1.1.0"))
        self.assertIsNone(parse_release_payload({**payload, "draft": True}, current_version="1.0.0"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
