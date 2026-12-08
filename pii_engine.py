"""
한국어 개인정보(PII) 탐지 및 비식별화 엔진
- 빠른 로컬 규칙·문맥 엔진 (외부 전송 없음, 즉시 실행)
- Schift 오픈소스 한국어 AI 모델 엔진 (schift-ko-pii, 로컬 실행)
- Schift OCR API 연동 지원 (선택, API 키 입력 시에만 사용)
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union


# 표준 카테고리 메타데이터 (UI 배지·필터·태그명과 1:1 매핑)
CATEGORY_META: Dict[str, Dict[str, str]] = {
    "private_person": {"label": "이름", "tag": "사람", "color": "person"},
    "private_phone": {"label": "전화번호", "tag": "전화번호", "color": "phone"},
    "rrn": {"label": "주민·외국인번호", "tag": "주민번호", "color": "rrn"},
    "private_address": {"label": "주소", "tag": "주소", "color": "address"},
    "private_email": {"label": "이메일", "tag": "이메일", "color": "email"},
    "account_number": {"label": "계좌번호", "tag": "계좌번호", "color": "finance"},
    "card_number": {"label": "카드번호", "tag": "카드번호", "color": "finance"},
    "id_number": {"label": "신분·사업자번호", "tag": "식별번호", "color": "rrn"},
    "birth_date": {"label": "생년월일", "tag": "생년월일", "color": "date"},
    "private_url": {"label": "URL·IP", "tag": "URL/IP", "color": "url"},
    "secret": {"label": "비밀키·토큰", "tag": "비밀키", "color": "secret"},
    "custom": {"label": "사용자 지정", "tag": "민감어", "color": "custom"},
}

DEFAULT_ENABLED_CATEGORIES = list(CATEGORY_META.keys())

# 한국 주요 성씨 (1글자 + 대표 복성)
KOREAN_SURNAMES_1 = set(
    "김이박최정강조윤장임한오서신권황안송류전홍고문양손배조백허유남심노정하곽성차주우구신임나전민유진지엄채원천방공강현함변염양변여추노도소신석선설마길주연방위표명기반왕금옥육인맹제모장남탁국여진어은편구용"
)
KOREAN_SURNAMES_2 = {"남궁", "황보", "제갈", "선우", "사공", "독고", "서문", "동방"}

# 이름 오탐 방지를 위한 일반명사/직함/기관 접미사 목록
NAME_STOPWORDS = {
    "복지관", "사회복지", "종합사회", "원주종합", "행정복지", "주민센터", "보건소",
    "담당자", "신청인", "대상자", "이용자", "보호자", "상담자", "상담원", "사회복지사",
    "주무관", "팀장님", "관장님", "부장님", "과장님", "대리님", "주임님", "선생님",
    "어르신", "보호자님", "당사자", "가구원", "세대주", "배우자", "자녀분", "수급자",
    "차상위", "기초생활", "건강보험", "국민연금", "주민등록", "개인정보", "상담일지",
    "사례관리", "지원금", "지원대상", "현물지원", "계좌이체", "예금주", "연락처",
    "전화번호", "휴대전화", "이메일", "생년월일", "도로명", "지번주소", "상세주소",
    "강원도", "강원특별", "원주시", "서울시", "부산시", "대구시", "인천시", "광주시",
    "대전시", "울산시", "세종시", "경기도", "충청북", "충청남", "전라북", "전라남",
    "경상북", "경상남", "제주도", "대한민국", "보건복지", "지자체", "공동모금",
    "월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일", "오전중",
    "오후중", "오늘중", "내일중", "이번주", "다음주", "지급일", "작성일", "상담일",
    "방문일", "접수일", "선정일", "확인서", "동의서", "신청서", "추천서", "영수증",
    "미지급", "지급완", "등록대", "보완요", "부적격", "해당없", "없음", "미상",
    "확인요", "검토중", "진행중", "완료됨", "예정임", "필요함", "가능함", "불가함",
    "강원", "원주", "춘천", "강릉", "속초", "서울", "부산", "대구", "인천", "광주",
    "대전", "울산", "세종", "경기", "충북", "충남", "전북", "전남", "경북", "경남",
    "제주", "국민", "신한", "우리", "하나", "농협", "기업", "카카오", "토스", "우체국",
    "새마을", "수협", "신협", "저축은행", "삼성", "현대", "롯데", "비씨",
}

NAME_BAD_SUFFIXES = (
    "시", "군", "구", "동", "읍", "면", "리", "로", "길", "관", "원", "실", "팀",
    "부", "과", "국", "청", "소", "처", "회", "단", "사", "장", "금", "비", "서",
    "표", "지", "일", "월", "년", "원", "명", "건", "회", "호", "층", "점", "역",
)

# ── 정형 정규식 패턴 ──────────────────────────────────────────────────────────

# 1) 주민등록번호 / 외국인등록번호 (완전 숫자 + 뒷자리 부분 마스킹 포함)
RE_RRN = re.compile(
    r"(?<!\d)(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))\s*[-–]\s*([1-8]\d{6}|[1-8]\*{6}|\*{7})(?!\d)"
)

# 2) 전화번호 (휴대전화, 유선전화, 인터넷전화, 부분 마스킹 번호)
RE_PHONE = re.compile(
    r"(?<!\d)("
    r"(?:01[016789])\s*[-.\s]\s*(?:\d{3,4}|\*{3,4})\s*[-.\s]\s*(?:\d{4}|\*{4})"
    r"|(?:02|0[3-6][1-5]|070|050\d)\s*[-.\s]\s*(?:\d{3,4}|\*{3,4})\s*[-.\s]\s*(?:\d{4}|\*{4})"
    r"|01[016789]\d{7,8}"
    r")(?!\d)"
)

# 3) 이메일
RE_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,12})(?![A-Za-z0-9._%+-])"
)

# 4) 신용/체크카드 번호 (4-4-4-4)
RE_CARD = re.compile(
    r"(?<!\d)((?:[3-6]\d{3}|9\d{3})[-\s]\d{4}[-\s](?:\d{4}|\*{4})[-\s](?:\d{4}|\*{4}))(?!\d)"
)

# 5) 은행 계좌번호 (문맥 키워드 동반 또는 하이픈 포함 10~15자리 패턴)
BANK_CONTEXT = (
    r"(?:국민|KB|신한|우리|하나|KEB|농협|NH|기업|IBK|카카오뱅크|카카오|토스뱅크|토스|케이뱅크|"
    r"우체국|새마을금고|새마을|수협|신협|SC제일|제일|씨티|대구|iM뱅크|부산|경남|광주|전북|제주|산업|KDB|저축은행|"
    r"계좌번호|계좌|입금계좌|지급계좌|통장번호|통장)"
)
RE_ACCOUNT_CTX = re.compile(
    rf"{BANK_CONTEXT}\s*(?:은행)?\s*[:：(\s]{{0,4}}([0-9]{{2,6}}-[0-9*]{{2,6}}(?:-[0-9*]{{1,7}}){{1,2}}|[0-9]{{10,14}})(?!\d)"
)
RE_ACCOUNT_HYPHEN = re.compile(
    r"(?<!\d)(\d{3,4}-\d{2,4}-\d{4,7}(?:-\d{1,3})?)(?!\d)"
)

# 6) 사업자등록번호 / 여권번호 / 운전면허번호 / 건강보험증번호
RE_BIZ_NO = re.compile(
    r"(?:사업자(?:등록)?번호|등록번호)\s*[:：]?\s*(\d{3}-\d{2}-\d{5})(?!\d)"
)
RE_PASSPORT = re.compile(
    r"(?:여권(?:번호)?)\s*[:：]?\s*([MSRGD]\d{8}|[MSRGD]\d{3}[A-Z]\d{4})(?![A-Z0-9])"
)
RE_DRIVER = re.compile(
    r"(?<!\d)((?:1[1-9]|2[0-8]|서울|부산|대구|인천|광주|대전|울산|경기|강원|충북|충남|전북|전남|경북|경남|제주)-\d{2}-\d{6}-\d{2})(?!\d)"
)

# 7) 생년월일 (문맥 키워드 동반 — 2자리 월/일 우선 매칭, 줄바꿈 제외)
RE_BIRTH_CTX = re.compile(
    r"(?:생년월일|출생일|생일)[ \t]*[:：]?[ \t]*((?:19|20)\d{2}[ \t]*[.\-/년][ \t]*(?:1[0-2]|0?[1-9])[ \t]*[.\-/월][ \t]*(?:3[01]|[12]\d|0?[1-9])(?:[ \t]*일)?|(?:19|20)\d{2}(?:1[0-2]|0[1-9])(?:3[01]|[12]\d|0[1-9]))"
)
RE_BIRTH_INLINE = re.compile(
    r"(?<!\d)((?:19|20)\d{2}[ \t]*년[ \t]*(?:1[0-2]|0?[1-9])[ \t]*월[ \t]*(?:3[01]|[12]\d|0?[1-9])[ \t]*일[ \t]*생)"
)

# 8) 한국 주소 (광역자치단체 + 시군구 + 도로명/지번 + 상세 호수)
PROVINCES = (
    r"(?:서울특별시|서울시|서울|부산광역시|부산시|대구광역시|대구시|인천광역시|인천시|"
    r"광주광역시|광주시|대전광역시|대전시|울산광역시|울산시|세종특별자치시|세종시|"
    r"경기도|강원특별자치도|강원도|충청북도|충북|충청남도|충남|"
    r"전북특별자치도|전라북도|전북|전라남도|전남|경상북도|경북|경상남도|경남|"
    r"제주특별자치도|제주도)"
)
RE_ADDRESS_FULL = re.compile(
    rf"({PROVINCES}\s+[가-힣]{{1,6}}(?:시|군|구)"
    rf"(?:\s+[가-힣0-9]{{1,12}}(?:구|읍|면|동|가|로|길|대로)\d*(?:번길|가길|안길|길|로)?)"
    rf"(?:\s+[가-힣0-9\-]+(?:로|길|번길|동|리|가|번지))?"
    rf"(?:\s+\d{{1,5}}(?:-\d{{1,5}})?(?:번지)?)?"
    rf"(?:[\s,]+(?:[가-힣A-Za-z0-9]+(?:아파트|빌라|주택|맨션|타운|오피스텔|빌딩|타워|단지|마을|주공))?)?"
    rf"(?:[\s,]+\d{{1,4}}동)?(?:[\s,]+\d{{1,4}}호)?(?:[\s,]+\d{{1,2}}층)?)"
)
RE_ADDRESS_CTX = re.compile(
    r"(?:주소|거주지|현주소|소재지|거소|자택)\s*[:：]\s*([^\n\r|;]{6,80})"
)

# 9) URL / IPv4 / 비밀키
RE_URL = re.compile(
    r"(https?://[^\s<>\"'\]\)]+|www\.[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s<>\"'\]\)]*)"
)
RE_IPV4 = re.compile(
    r"(?<!\d)((?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d))(?!\d)"
)
RE_SECRET = re.compile(
    r"\b(sk-(?:ocr|proj|live|test|ant)?-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{20,})\b"
)

# 10) 한국인 이름 (라벨 기반 + 호칭/문맥 기반)
NAME_LABELS = (
    r"(?:성명|이름|대상자(?:명)?|이용자(?:명)?|내담자(?:명)?|신청인|신청자|수급자|보호자(?:명)?|"
    r"의뢰인|피고|원고|채무자|예금주|수령인|담당자|상담자|작성자|추천인|세대주|배우자|대표자|고객명|회원명)"
)
RE_NAME_LABEL = re.compile(
    rf"{NAME_LABELS}\s*[:：]\s*([가-힣]{{2,4}}|[가-힣]○[가-힣]|[가-힣]\*[가-힣])(?![가-힣])"
)
RE_NAME_HONORIFIC = re.compile(
    r"(?<![가-힣])([가-힣]{2,4})\s*(?:어르신|씨|님|선생님|할머니|할아버지|아동|학생|보호자|대상자|이용자|내담자|대표|원장)(?=(?:과|와|은|는|이|가|을|를|의|에게|께|께서|도|만|까지|부터|로|으로)?(?![가-힣]))"
)
RE_NAME_PAREN = re.compile(
    r"(?<![가-힣])([가-힣]{2,4})\s*\(\s*(?:남|여|남성|여성|만?\s*\d{1,3}\s*세|\d{2}년생)"
)
RE_NAME_SUBJECT = re.compile(
    r"(?:대상자|이용자|내담자|신청인|보호자|피고|원고|의뢰인|고객|어르신)\s+([가-힣]{2,4})(?=(?:은|는|이|가|을|를|의|과|와|에게|께서|씨|님|\s|\(|,|\\.))"
)


def _luhn_valid(digits: str) -> bool:
    if len(digits) < 13 or len(digits) > 19 or not digits.isdigit():
        return False
    total = 0
    rev = digits[::-1]
    for i, ch in enumerate(rev):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _is_likely_korean_name(candidate: str) -> bool:
    word = candidate.strip()
    if len(word) < 2 or len(word) > 4:
        return False
    if word in NAME_STOPWORDS:
        return False
    if "○" in word or "*" in word:
        return word[0] in KOREAN_SURNAMES_1
    if len(word) == 4:
        return word[:2] in KOREAN_SURNAMES_2
    if word[0] not in KOREAN_SURNAMES_1:
        return False
    # 2~3글자 일반 행정어·지명 오탐 차단
    if any(word.endswith(suf) for suf in ("복지", "센터", "기관", "지원", "상담", "관리", "현황", "내역", "금액", "지급", "신청", "접수", "선정", "평가", "서명", "동의", "안내", "조회", "기록", "보고", "계획", "일지", "명단", "주소", "번호", "계좌", "은행", "카드")):
        return False
    if len(word) == 2 and word.endswith(NAME_BAD_SUFFIXES):
        return False
    return True


@dataclass
class Span:
    start: int
    end: int
    text: str
    category: str
    source: str = "rule"
    confidence: float = 0.95
    custom_replacement: Optional[str] = None


# ── Schift 오픈소스 AI 모델 지연 로더 ─────────────────────────────────────────

class SchiftAIHolder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._package_available: Optional[bool] = None
        self._model_loaded: bool = False
        self._loading: bool = False
        self._last_error: Optional[str] = None
        self._detect_fn = None

    def check_package(self) -> bool:
        if self._package_available is None:
            try:
                import importlib.util
                self._package_available = importlib.util.find_spec("schift_ko_pii") is not None
            except Exception:
                self._package_available = False
        return bool(self._package_available)

    def status(self) -> Dict[str, Any]:
        pkg = self.check_package()
        cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")
        cached = False
        if os.path.isdir(cache_dir):
            try:
                cached = any("schift-ko-pii" in name for name in os.listdir(cache_dir))
            except OSError:
                cached = False
        return {
            "package_installed": pkg,
            "model_loaded": self._model_loaded,
            "model_cached": cached,
            "loading": self._loading,
            "error": self._last_error,
            "model_id": os.environ.get("SCHIFT_KO_PII_MODEL_ID", "schift-io/schift-ko-pii-ax-v1"),
        }

    def ensure_loaded(self) -> bool:
        if self._model_loaded and self._detect_fn is not None:
            return True
        if not self.check_package():
            self._last_error = "schift-ko-pii 패키지가 설치되어 있지 않습니다."
            return False
        with self._lock:
            if self._model_loaded and self._detect_fn is not None:
                return True
            self._loading = True
            self._last_error = None
            try:
                import schift_ko_pii  # type: ignore
                # 워밍업 호출로 모델 로드
                schift_ko_pii.detect("테스트")
                self._detect_fn = schift_ko_pii.detect
                self._model_loaded = True
                return True
            except Exception as exc:
                self._last_error = str(exc)
                return False
            finally:
                self._loading = False

    def detect(self, text: str) -> List[Span]:
        if not self.ensure_loaded() or self._detect_fn is None:
            return []
        raw_spans = self._detect_fn(text)
        mapped: List[Span] = []
        label_map = {
            "private_person": "private_person",
            "private_address": "private_address",
            "private_phone": "private_phone",
            "private_email": "private_email",
            "private_url": "private_url",
            "account_number": "account_number",
            "secret": "secret",
            "private_date": "birth_date",
        }
        for item in raw_spans:
            start = int(item.get("start", 0))
            end = int(item.get("end", 0))
            if end <= start or start < 0 or end > len(text):
                continue
            raw_label = str(item.get("label", ""))
            span_text = text[start:end]
            cat = label_map.get(raw_label, "custom")
            # schift_ko_pii는 주민번호도 account_number로 묶는 경우가 있어 세분화
            if cat == "account_number" and RE_RRN.fullmatch(span_text.strip()):
                cat = "rrn"
            elif cat == "account_number" and RE_CARD.fullmatch(span_text.strip()):
                cat = "card_number"
            score = float(item.get("score", 0.92)) if item.get("score") is not None else 0.92
            mapped.append(
                Span(
                    start=start,
                    end=end,
                    text=span_text,
                    category=cat,
                    source="schift_ai",
                    confidence=round(score, 3),
                )
            )
        return mapped


SCHIFT_AI = SchiftAIHolder()


# ── 규칙·문맥 기반 탐지 ──────────────────────────────────────────────────────

def detect_with_rules(
    text: str,
    enabled_categories: Optional[List[str]] = None,
    custom_terms: Optional[List[str]] = None,
) -> List[Span]:
    enabled = set(enabled_categories or DEFAULT_ENABLED_CATEGORIES)
    spans: List[Span] = []

    def add(start: int, end: int, cat: str, conf: float = 0.96, source: str = "rule") -> None:
        if cat not in enabled:
            return
        if end <= start:
            return
        snippet = text[start:end]
        if not snippet.strip():
            return
        spans.append(Span(start=start, end=end, text=snippet, category=cat, source=source, confidence=conf))

    # 1. 주민·외국인등록번호
    if "rrn" in enabled:
        for m in RE_RRN.finditer(text):
            add(m.start(), m.end(), "rrn", 0.99)

    # 2. 비밀키·토큰
    if "secret" in enabled:
        for m in RE_SECRET.finditer(text):
            add(m.start(1), m.end(1), "secret", 0.98)

    # 3. 이메일
    if "private_email" in enabled:
        for m in RE_EMAIL.finditer(text):
            add(m.start(1), m.end(1), "private_email", 0.99)

    # 4. 전화번호
    if "private_phone" in enabled:
        for m in RE_PHONE.finditer(text):
            raw = m.group(1)
            digits = re.sub(r"\D", "", raw)
            # 일반 숫자 오탐 방지 (최소 9자리 이상 또는 마스킹 포함)
            if len(digits) >= 9 or "*" in raw:
                add(m.start(1), m.end(1), "private_phone", 0.98)

    # 5. 카드번호
    if "card_number" in enabled:
        for m in RE_CARD.finditer(text):
            raw = m.group(1)
            digits = re.sub(r"\D", "", raw)
            if "*" in raw or _luhn_valid(digits) or len(digits) == 16:
                add(m.start(1), m.end(1), "card_number", 0.95)

    # 6. 계좌번호
    if "account_number" in enabled:
        for m in RE_ACCOUNT_CTX.finditer(text):
            add(m.start(1), m.end(1), "account_number", 0.96)
        for m in RE_ACCOUNT_HYPHEN.finditer(text):
            raw = m.group(1)
            # 전화번호/주민번호/사업자번호/날짜 형태 제외
            if RE_PHONE.fullmatch(raw) or RE_RRN.fullmatch(raw):
                continue
            digits = re.sub(r"\D", "", raw)
            if 10 <= len(digits) <= 15:
                add(m.start(1), m.end(1), "account_number", 0.88)

    # 7. 사업자·여권·운전면허
    if "id_number" in enabled:
        for m in RE_BIZ_NO.finditer(text):
            add(m.start(1), m.end(1), "id_number", 0.97)
        for m in RE_PASSPORT.finditer(text):
            add(m.start(1), m.end(1), "id_number", 0.96)
        for m in RE_DRIVER.finditer(text):
            add(m.start(1), m.end(1), "id_number", 0.97)

    # 8. 생년월일
    if "birth_date" in enabled:
        for m in RE_BIRTH_CTX.finditer(text):
            add(m.start(1), m.end(1), "birth_date", 0.95)
        for m in RE_BIRTH_INLINE.finditer(text):
            add(m.start(1), m.end(1), "birth_date", 0.93)

    # 9. 주소 (도로명/지번 전체 + 라벨 문맥)
    if "private_address" in enabled:
        for m in RE_ADDRESS_FULL.finditer(text):
            addr = m.group(1).rstrip(".,;)| ")
            add(m.start(1), m.start(1) + len(addr), "private_address", 0.94)
        for m in RE_ADDRESS_CTX.finditer(text):
            raw = m.group(1).strip().rstrip(".,;)| ")
            # 주소 관련 지명/도로 요소가 하나라도 포함될 때만
            if re.search(r"(?:시|군|구|동|읍|면|로|길|번지|아파트|빌라|호|층)", raw):
                # 문장 꼬리(연락처/전화/이메일 등)에서 자르기
                cut = re.split(r"(?:\s+(?:연락처|전화|휴대폰|이메일|성명|주민|계좌)\s*[:：]|이고\s|이며\s|입니다|이다)", raw)[0].strip().rstrip(",.")
                if len(cut) >= 6:
                    s = text.find(cut, m.start(1))
                    if s != -1:
                        add(s, s + len(cut), "private_address", 0.91)

    # 10. URL / IPv4
    if "private_url" in enabled:
        for m in RE_URL.finditer(text):
            url = m.group(1).rstrip(".,;)")
            add(m.start(1), m.start(1) + len(url), "private_url", 0.95)
        for m in RE_IPV4.finditer(text):
            add(m.start(1), m.end(1), "private_url", 0.90)

    # 11. 한국인 이름 (라벨·호칭·문맥) + 같은 문서 내 동일 이름 재등장 일관 탐지
    if "private_person" in enabled:
        found_names: set[str] = set()
        for pattern, conf in (
            (RE_NAME_LABEL, 0.95),
            (RE_NAME_PAREN, 0.93),
            (RE_NAME_SUBJECT, 0.90),
            (RE_NAME_HONORIFIC, 0.89),
        ):
            for m in pattern.finditer(text):
                cand = m.group(1)
                if _is_likely_korean_name(cand):
                    add(m.start(1), m.end(1), "private_person", conf)
                    if len(cand) >= 2:
                        found_names.add(cand)
        for name in found_names:
            for m in re.finditer(rf"(?<![가-힣]){re.escape(name)}(?=(?:은|는|이|가|을|를|의|과|와|에게|께|께서|도|만|씨|님|[^가-힣]|$))", text):
                add(m.start(), m.end(), "private_person", 0.91)

    # 12. 사용자 지정 민감어
    if "custom" in enabled and custom_terms:
        for term in custom_terms:
            t = term.strip()
            if len(t) < 2:
                continue
            for m in re.finditer(re.escape(t), text):
                add(m.start(), m.end(), "custom", 1.0, source="custom")

    return spans


# ── 중복/겹침 병합 및 화이트리스트 필터 ───────────────────────────────────────

CATEGORY_PRIORITY = {
    "manual": 110,
    "custom": 100,
    "rrn": 95,
    "secret": 92,
    "private_email": 90,
    "card_number": 88,
    "id_number": 86,
    "private_phone": 85,
    "account_number": 80,
    "private_address": 78,
    "birth_date": 74,
    "private_url": 70,
    "private_person": 65,
}


def merge_spans(
    spans: List[Span],
    allow_terms: Optional[List[str]] = None,
) -> List[Span]:
    allow_set = {t.strip() for t in (allow_terms or []) if t.strip()}
    filtered = [s for s in spans if s.source == "manual" or s.text.strip() not in allow_set]
    if not filtered:
        return []

    # 우선순위: 수동 지정 최우선, 카테고리 우선순위, 긴 span, 높은 신뢰도, 앞 위치
    ranked = sorted(
        filtered,
        key=lambda s: (
            -(1 if s.source == "manual" else 0),
            -CATEGORY_PRIORITY.get(s.category, 50),
            -(s.end - s.start),
            -s.confidence,
            s.start,
        ),
    )

    accepted: List[Span] = []
    for cand in ranked:
        overlaps = any(not (cand.end <= a.start or cand.start >= a.end) for a in accepted)
        if not overlaps:
            accepted.append(cand)

    accepted.sort(key=lambda s: s.start)
    return accepted


# ── 마스킹 문자열 생성 (4종 스타일) ───────────────────────────────────────────

def _partial_mask(text: str, category: str) -> str:
    s = text.strip()
    if category == "private_person":
        if len(s) <= 1:
            return "*"
        if len(s) == 2:
            return s[0] + "*"
        return s[0] + ("*" * (len(s) - 2)) + s[-1]
    if category == "private_phone":
        parts = re.split(r"([-.\s])", s)
        if len(parts) >= 5:
            parts[2] = "*" * len(parts[2])
            return "".join(parts)
        return s[:3] + "****" + s[-4:] if len(s) >= 8 else "*" * len(s)
    if category == "rrn":
        if "-" in s:
            left, right = s.split("-", 1)
            return f"{left}-{right[:1]}{'*' * max(0, len(right) - 1)}"
        return s[:6] + "*******"
    if category == "private_email" and "@" in s:
        user, domain = s.split("@", 1)
        keep = min(2, max(1, len(user) // 2))
        return user[:keep] + ("*" * max(2, len(user) - keep)) + "@" + domain
    if category == "private_address":
        tokens = s.split()
        if len(tokens) >= 2:
            return " ".join(tokens[:2]) + " ***"
        return s[:4] + "***"
    if category in ("account_number", "card_number", "id_number"):
        if len(s) <= 6:
            return "*" * len(s)
        return s[:4] + re.sub(r"\d", "*", s[4:-2]) + s[-2:]
    if len(s) <= 3:
        return "*" * len(s)
    return s[:2] + "*" * max(2, len(s) - 3) + s[-1:]


def format_replacement(
    original: str,
    category: str,
    style: str,
    index_for_cat: int,
) -> str:
    meta = CATEGORY_META.get(category, {"tag": "개인정보"})
    tag = meta["tag"]
    if style == "tag":
        return f"[{tag}{index_for_cat}]"
    if style == "circle":
        length = max(3, min(8, len(original.strip())))
        return "○" * length
    if style == "asterisk":
        length = max(3, min(10, len(original.strip())))
        return "*" * length
    if style == "partial":
        return _partial_mask(original, category)
    return f"[{tag}{index_for_cat}]"


# ── 통합 분석/마스킹 진입점 ───────────────────────────────────────────────────

def analyze_and_mask(
    text: str,
    engine: str = "fast",
    mode: str = "both",
    style: str = "tag",
    enabled_categories: Optional[List[str]] = None,
    custom_terms: Optional[List[str]] = None,
    allow_terms: Optional[List[str]] = None,
    disabled_span_ids: Optional[List[Union[int, str]]] = None,
    manual_spans: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    텍스트에서 PII를 탐지하고 Schift 호환 모드(redact / show / both)로 결과를 반환한다.
    사용자가 직접 드래그해 지정한 manual_spans도 최우선으로 통합한다.
    """
    enabled = set(enabled_categories or DEFAULT_ENABLED_CATEGORIES)
    used_engine = "fast"
    engine_notice: Optional[str] = None

    spans = detect_with_rules(text, enabled_categories=list(enabled), custom_terms=custom_terms)

    if engine == "schift_ai":
        if SCHIFT_AI.check_package():
            ai_spans = SCHIFT_AI.detect(text)
            if ai_spans:
                used_engine = "schift_ai"
                spans.extend([s for s in ai_spans if s.category in enabled])
            elif SCHIFT_AI._model_loaded:
                used_engine = "schift_ai"
            else:
                engine_notice = (
                    f"Schift AI 모델 로드에 실패해 빠른 로컬 규칙 엔진으로 처리했습니다. "
                    f"({SCHIFT_AI._last_error or '오프라인/모델 미다운로드'})"
                )
        else:
            engine_notice = "schift-ko-pii 패키지가 없어 빠른 로컬 규칙 엔진으로 처리했습니다."

    # 사용자가 직접 드래그해 추가한 수동 마스킹 영역 반영
    for ms in manual_spans or []:
        try:
            ms_start = int(ms.get("start", -1))
            ms_end = int(ms.get("end", -1))
        except (TypeError, ValueError):
            continue
        if 0 <= ms_start < ms_end <= len(text):
            snippet = text[ms_start:ms_end]
            if snippet.strip():
                cat = str(ms.get("category") or "custom")
                if cat not in CATEGORY_META:
                    cat = "custom"
                custom_rep = str(ms.get("replacement") or "").strip() or None
                spans.append(
                    Span(
                        start=ms_start,
                        end=ms_end,
                        text=snippet,
                        category=cat,
                        source="manual",
                        confidence=1.0,
                        custom_replacement=custom_rep,
                    )
                )

    merged = merge_spans(spans, allow_terms=allow_terms)
    # 항목 ID는 목록 순번이 아니라 원문 위치("시작-끝")로 정한다.
    # 순번을 쓰면 앞쪽에 직접 가리기를 추가할 때 '가림 취소'가 다른 항목으로 옮겨 간다.
    disabled_set = {str(x) for x in (disabled_span_ids or [])}

    # 동일 (카테고리, 원문)에는 동일한 대치 토큰 부여 → 문맥 일관성 유지
    cat_counters: Dict[str, int] = {}
    value_to_replacement: Dict[Tuple[str, str], str] = {}
    entities: List[Dict[str, Any]] = []

    for sp in merged:
        span_id = f"{sp.start}-{sp.end}"
        if sp.custom_replacement:
            replacement = sp.custom_replacement
        else:
            key = (sp.category, sp.text)
            if key not in value_to_replacement:
                cat_counters[sp.category] = cat_counters.get(sp.category, 0) + 1
                value_to_replacement[key] = format_replacement(
                    sp.text, sp.category, style, cat_counters[sp.category]
                )
            replacement = value_to_replacement[key]
        active = span_id not in disabled_set
        meta = CATEGORY_META.get(sp.category, {"label": sp.category, "tag": "개인정보", "color": "custom"})
        entities.append(
            {
                "id": span_id,
                "start": sp.start,
                "end": sp.end,
                "text": sp.text,
                "category": sp.category,
                "label": meta["label"],
                "color": meta["color"],
                "replacement": replacement,
                "source": sp.source,
                "confidence": sp.confidence,
                "active": active,
            }
        )

    # 마스킹 적용
    out_parts: List[str] = []
    cursor = 0
    mapping: List[Dict[str, str]] = []
    seen_map: set[Tuple[str, str]] = set()
    category_counts: Dict[str, int] = {}

    for ent in entities:
        if ent["active"]:
            category_counts[ent["category"]] = category_counts.get(ent["category"], 0) + 1
            out_parts.append(text[cursor : ent["start"]])
            out_parts.append(ent["replacement"])
            cursor = ent["end"]
            pair = (ent["replacement"], ent["text"])
            if pair not in seen_map:
                seen_map.add(pair)
                mapping.append(
                    {
                        "token": ent["replacement"],
                        "original": ent["text"],
                        "category": ent["category"],
                        "label": ent["label"],
                    }
                )
    out_parts.append(text[cursor:])
    masked_text = "".join(out_parts)

    return {
        "engine_requested": engine,
        "engine_used": used_engine,
        "engine_notice": engine_notice,
        "mode": mode,
        "style": style,
        "original_text": text,
        "masked_text": masked_text,
        "entities": entities,
        "mapping": mapping,
        "summary": {
            "total_detected": len(entities),
            "active_masked": sum(1 for e in entities if e["active"]),
            "excluded": sum(1 for e in entities if not e["active"]),
            "by_category": category_counts,
        },
    }


def restore_text(masked_text: str, mapping: List[Dict[str, str]]) -> str:
    """매핑표를 이용해 마스킹된 텍스트를 원문으로 역치환한다."""
    result = masked_text
    # 긴 토큰부터 치환해 부분 겹침 방지
    ordered = sorted(mapping, key=lambda m: -len(m.get("token", "")))
    for item in ordered:
        token = item.get("token", "")
        original = item.get("original", "")
        if token and original:
            result = result.replace(token, original)
    return result
