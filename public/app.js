/* PII 쉴드 · 인터랙티브 검토·직접 가림·처리 진행·실시간 업데이트 UI */

const state = {
  inputMode: "file",
  engine: "fast",
  mode: "both",
  style: "tag",
  apiPrivacy: "private",
  categories: {},
  enabledCategories: new Set(),
  disabledSpanIds: new Set(),
  manualSpans: [], // [{ start, end, text, category, replacement }]
  manualBoxes: [], // [{ id, page, x0, y0, x1, y1, category, originalText, replacement }]
  drawBoxMode: true, // 이미지·PDF 위에서 바로 드래그해 가릴 수 있도록 기본 켜짐
  history: [], // Undo 스택
  pendingSelection: null, // { start, end, text }
  pendingBoxEdit: null, // { box, isNew }
  sessionId: null,
  currentFilename: null,
  lastResult: null,
  pdfCompareView: "split",
  calcSpeed: "realtime",
  samples: [],
  updatePollTimer: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

let toastTimer = null;
function showToast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function parseListInput(val) {
  return (val || "")
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

// ── Undo 히스토리 관리 ────────────────────────────────────────────────────────

function pushHistory() {
  state.history.push({
    disabledSpanIds: Array.from(state.disabledSpanIds),
    manualSpans: state.manualSpans.map((s) => ({ ...s })),
    manualBoxes: state.manualBoxes.map((b) => ({ ...b })),
  });
  if (state.history.length > 40) state.history.shift();
  updateUndoBtn();
}

function updateUndoBtn() {
  $("#undoBtn").disabled = state.history.length === 0;
}

async function undoLastAction() {
  if (!state.history.length) return;
  const prev = state.history.pop();
  state.disabledSpanIds = new Set(prev.disabledSpanIds);
  state.manualSpans = prev.manualSpans;
  state.manualBoxes = prev.manualBoxes;
  updateUndoBtn();
  updateManualBoxControls();
  await reprocessCurrent(false);
  showToast("마지막 변경을 되돌렸습니다.");
}

// ── 실시간 처리 진행 화면 컨트롤러 ────────────────────────────────────────────

let procInterval = null;
let procStepTimers = [];

function showProcessing(title, metaText, isOcrLikely) {
  $("#emptyStage").classList.add("hidden");
  $("#resultWorkspace").classList.add("hidden");
  $("#processingStage").classList.remove("hidden");
  $("#processingTitle").textContent = title;
  $("#processingFileMeta").textContent = metaText;
  $("#processingTimer").textContent = "0.0초";

  const step2 = document.querySelector('#progressSteps li[data-step="2"] span:last-child');
  if (step2) {
    step2.textContent = isOcrLikely
      ? "무료 로컬 한국어 OCR 글자·좌표 추출"
      : "문서 본문 및 표 구조 추출";
  }

  setProgressStep(1, 22);
  const started = performance.now();
  clearInterval(procInterval);
  procStepTimers.forEach(clearTimeout);
  procStepTimers = [];

  procInterval = setInterval(() => {
    const sec = ((performance.now() - started) / 1000).toFixed(1);
    $("#processingTimer").textContent = `${sec}초`;
  }, 100);

  procStepTimers.push(
    setTimeout(() => setProgressStep(2, isOcrLikely ? 58 : 65), 260),
    setTimeout(() => setProgressStep(3, 86), isOcrLikely ? 1400 : 750)
  );
}

function setProgressStep(activeStep, percent) {
  $$("#progressSteps li").forEach((li) => {
    const num = Number(li.dataset.step);
    li.classList.toggle("is-done", num < activeStep);
    li.classList.toggle("is-active", num === activeStep);
  });
  $("#progressBarFill").style.width = `${percent}%`;
}

function hideProcessing() {
  clearInterval(procInterval);
  procStepTimers.forEach(clearTimeout);
  procStepTimers = [];
  $("#progressBarFill").style.width = "100%";
  $("#processingStage").classList.add("hidden");
}

// ── 초기화 ────────────────────────────────────────────────────────────────────

async function init() {
  bindEvents();

  try {
    const [statusRes, samplesRes] = await Promise.all([
      fetch("/api/status").then((r) => r.json()),
      fetch("/api/samples").then((r) => r.json()),
    ]);

    if (statusRes.version) {
      $("#versionTag").textContent = `v${statusRes.version}`;
    }
    state.categories = statusRes.categories || {};
    state.enabledCategories = new Set(Object.keys(state.categories));
    renderCategoryToggles();
    renderAiStatus(statusRes.schift_ai);
    renderOcrStatus(statusRes.local_ocr);
    renderUpdaterStatus(statusRes.updater);

    state.samples = samplesRes.samples || [];
    renderSampleChips();
  } catch (err) {
    showToast("서버 연결에 실패했습니다. 실행 상태를 확인해 주세요.");
  }
}

function renderOcrStatus(ocr) {
  const badge = $("#ocrStatusBadge");
  if (!badge) return;
  if (ocr?.package_installed) {
    badge.textContent = "무료 로컬 OCR";
    badge.style.color = "var(--brand-soft-fg)";
    badge.style.background = "var(--brand-soft)";
    badge.style.borderColor = "var(--brand-line)";
  } else {
    badge.textContent = "로컬 OCR 미설치";
  }
}

function renderAiStatus(ai) {
  const dot = $("#aiStatusDot");
  const label = $("#aiStatusLabel");
  dot.className = "mini-dot";
  if (!ai) {
    label.textContent = "AI 확인 불가";
    return;
  }
  if (ai.loading) {
    dot.classList.add("is-loading");
    label.textContent = "AI 로딩 중…";
  } else if (ai.model_loaded) {
    dot.classList.add("is-ready");
    label.textContent = "Schift AI 준비됨";
  } else if (ai.package_installed) {
    dot.classList.add("is-cached");
    label.textContent = ai.model_cached ? "Schift AI 대기" : "Schift AI 준비";
  } else {
    label.textContent = "규칙 엔진 전용";
  }
}

function renderUpdaterStatus(upd) {
  if (!upd) return;
  const btn = $("#updateCheckBtn");
  const btnLabel = $("#updateBtnLabel");
  const banner = $("#updateBanner");

  if (upd.downloading) {
    btnLabel.textContent = `업데이트 중 ${upd.progress || 0}%`;
    btn.disabled = true;
    banner.classList.remove("hidden");
    $("#updateBannerTitle").textContent = upd.status_text || "업데이트 설치 중…";
    $("#installUpdateBtn").disabled = true;
    return;
  }

  btn.disabled = Boolean(upd.checking);
  if (upd.checking) {
    btnLabel.textContent = "확인 중…";
    return;
  }

  if (upd.update_available && upd.latest_version) {
    btnLabel.textContent = `v${upd.latest_version} 업데이트`;
    btn.classList.remove("btn-subtle");
    btn.classList.add("btn-primary");
    banner.classList.remove("hidden");
    $("#updateBannerTitle").textContent = `새 버전 v${upd.latest_version}을 바로 설치할 수 있습니다`;
    $("#updateBannerDesc").textContent = `현재 v${upd.current_version} · GitHub(${upd.repository}) 검증 릴리스`;
    $("#releasePageLink").href = upd.release_url || upd.repo_url;
    $("#installUpdateBtn").disabled = !upd.can_auto_install;
    $("#installUpdateBtn").textContent = upd.can_auto_install ? "지금 자동 업데이트" : "GitHub에서 내려받기";
  } else {
    btnLabel.textContent = "업데이트 확인";
    btn.classList.remove("btn-primary");
    btn.classList.add("btn-subtle");
    banner.classList.add("hidden");
  }
}

function renderCategoryToggles() {
  const grid = $("#categoryGrid");
  grid.innerHTML = "";
  const entries = Object.entries(state.categories);
  for (const [key, meta] of entries) {
    const checked = state.enabledCategories.has(key);
    const label = document.createElement("label");
    label.className = `cat-toggle ${checked ? "is-checked" : ""}`;
    label.innerHTML = `<input type="checkbox" value="${escapeHtml(key)}" ${checked ? "checked" : ""} /><span>${escapeHtml(meta.label)}</span>`;
    const cb = label.querySelector("input");
    cb.addEventListener("change", () => {
      if (cb.checked) state.enabledCategories.add(key);
      else state.enabledCategories.delete(key);
      label.classList.toggle("is-checked", cb.checked);
      $("#activeCatCount").textContent = `${state.enabledCategories.size}/${entries.length}`;
      reprocessCurrent(true);
    });
    grid.appendChild(label);
  }
  $("#activeCatCount").textContent = `${state.enabledCategories.size}/${entries.length}`;
}

function renderSampleChips() {
  const wrap = $("#sampleChips");
  wrap.innerHTML = "";
  for (const sample of state.samples) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sample-chip";
    btn.textContent = sample.title;
    btn.title = sample.subtitle;
    btn.addEventListener("click", () => loadSample(sample));
    wrap.appendChild(btn);
  }
}

async function loadSample(sample) {
  const ext = sample.filename.split(".").pop().toLowerCase();
  if (ext === "csv" || ext === "json") {
    const file = new File([sample.text], sample.filename, { type: "text/plain" });
    switchInputMode("file");
    await uploadAndAnalyzeFile(file);
  } else {
    switchInputMode("text");
    await clearSessionSilent();
    resetManualEdits();
    $("#sourceTextarea").value = sample.text;
    state.currentFilename = sample.filename;
    await analyzeText();
  }
  showToast(`'${sample.title}' 가상 예시를 불러왔습니다.`);
}

function resetManualEdits() {
  state.disabledSpanIds.clear();
  state.manualSpans = [];
  state.manualBoxes = [];
  state.history = [];
  state.drawBoxMode = true;
  hideBoxEditPopover();
  updateUndoBtn();
  updateDrawModeUI();
  updateManualBoxControls();
}

// ── 이벤트 바인딩 ─────────────────────────────────────────────────────────────

function bindEvents() {
  // 상단 탭
  $$(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      $$(".nav-tab").forEach((b) => {
        const active = b.dataset.tab === target;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });
      $$(".tab-panel").forEach((p) => p.classList.toggle("is-active", p.id === `tab-${target}`));
    });
  });

  // 입력 방식
  $("#inputModeFile").addEventListener("click", () => switchInputMode("file"));
  $("#inputModeText").addEventListener("click", () => switchInputMode("text"));

  // 드롭존 & 파일 선택
  const dropZone = $("#dropZone");
  const fileInput = $("#fileInput");
  ["dragenter", "dragover"].forEach((ev) => {
    dropZone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropZone.classList.add("is-dragover");
    });
  });
  ["dragleave", "drop"].forEach((ev) => {
    dropZone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropZone.classList.remove("is-dragover");
    });
  });
  dropZone.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) uploadAndAnalyzeFile(file);
  });
  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (file) uploadAndAnalyzeFile(file);
    fileInput.value = "";
  });

  $("#clearSessionBtn").addEventListener("click", async () => {
    await clearSession();
    resetStageToEmpty();
    showToast("메모리에서 파일과 분석 결과를 즉시 삭제했습니다.");
  });

  $("#analyzeTextBtn").addEventListener("click", () => {
    resetManualEdits();
    analyzeText();
  });

  $("#emptySampleBtn").addEventListener("click", () => {
    if (state.samples[0]) loadSample(state.samples[0]);
  });
  $("#emptyUploadBtn").addEventListener("click", () => {
    switchInputMode("file");
    $("#fileInput").click();
  });

  // 출력 모드 & 가림 스타일
  $$("#modeControl .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      $$("#modeControl .seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      applyModeLayout();
    });
  });

  $$("#styleControl .style-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.style = btn.dataset.style;
      $$("#styleControl .style-chip").forEach((b) => b.classList.toggle("is-active", b === btn));
      reprocessCurrent(false);
    });
  });

  // 엔진 선택
  $$("#engineControl input[name='engine']").forEach((radio) => {
    radio.addEventListener("change", () => {
      state.engine = radio.value;
      $$("#engineControl .engine-option").forEach((opt) => {
        opt.classList.toggle("is-selected", opt.querySelector("input").checked);
      });
      const isCloud = state.engine === "schift_api";
      $("#schiftApiBox").classList.toggle("hidden", !isCloud);
      updatePrivacyPill(isCloud);
      if (!isCloud && state.lastResult) reprocessCurrent(true);
    });
  });

  $$("#apiPrivacyControl .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.apiPrivacy = btn.dataset.privacy;
      $$("#apiPrivacyControl .seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
    });
  });

  $("#applyRulesBtn").addEventListener("click", () => reprocessCurrent(true));

  // 모두 가리기 / 모두 취소 / 되돌리기
  $("#enableAllBtn").addEventListener("click", () => {
    pushHistory();
    state.disabledSpanIds.clear();
    reprocessCurrent(false);
  });
  $("#disableAllBtn").addEventListener("click", () => {
    if (!state.lastResult) return;
    pushHistory();
    state.disabledSpanIds = new Set((state.lastResult.entities || []).map((e) => e.id));
    reprocessCurrent(false);
  });
  $("#undoBtn").addEventListener("click", undoLastAction);

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
      e.preventDefault();
      undoLastAction();
    }
  });

  // 원문 검토 드래그 선택 -> 직접 가리기 팝오버
  $("#annotatedViewer").addEventListener("mouseup", handleTextSelection);
  $("#applyManualMaskBtn").addEventListener("click", confirmManualTextMask);
  $("#selectionReplacement").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      confirmManualTextMask();
    }
  });
  $("#closePopoverBtn").addEventListener("click", hideSelectionPopover);

  // 직접 박스 설정 팝오버
  $("#saveBoxEditBtn").addEventListener("click", commitBoxEditPopover);
  $("#cancelBoxEditBtn").addEventListener("click", cancelBoxEditPopover);
  $("#boxCategoryInput").addEventListener("change", () => {
    if (!state.pendingBoxEdit) return;
    const cat = $("#boxCategoryInput").value || "custom";
    const meta = BOX_CATEGORY_META[cat] || BOX_CATEGORY_META.custom;
    // 사용자가 커스텀 치환값을 아직 안 고쳤으면 유형에 맞춰 기본 치환값 갱신
    if (!state.pendingBoxEdit.repEdited) {
      const nextIdx = state.manualBoxes.filter((b) => b.category === cat).length + (state.pendingBoxEdit.isNew ? 1 : 0);
      $("#boxReplacementInput").value = `[${meta.tag}${Math.max(1, nextIdx)}]`;
    }
  });
  $("#boxReplacementInput").addEventListener("input", () => {
    if (state.pendingBoxEdit) state.pendingBoxEdit.repEdited = true;
  });
  ["#boxOriginalInput", "#boxReplacementInput"].forEach((sel) => {
    $(sel).addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        commitBoxEditPopover();
      } else if (e.key === "Escape") {
        e.preventDefault();
        cancelBoxEditPopover();
      }
    });
  });

  document.addEventListener("mousedown", (e) => {
    const pop = $("#selectionPopover");
    if (!pop.classList.contains("hidden") && !pop.contains(e.target) && !$("#annotatedViewer").contains(e.target)) {
      hideSelectionPopover();
    }
  });

  // 이미지·PDF 직접 박스 그리기 토글
  $("#drawBoxToggleBtn").addEventListener("click", () => {
    state.drawBoxMode = !state.drawBoxMode;
    updateDrawModeUI();
  });
  $("#clearManualBoxesBtn").addEventListener("click", () => {
    if (!state.manualBoxes.length) return;
    pushHistory();
    state.manualBoxes = [];
    updateManualBoxControls();
    rerenderManualBoxOverlays();
    syncManualBoxesToSummaryAndTable();
    showToast("직접 그린 가림 박스를 모두 삭제했습니다.");
  });

  $$("#pdfCompareToggle .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.pdfCompareView = btn.dataset.view;
      $$("#pdfCompareToggle .seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      if (state.lastResult?.file_meta?.pdf_previews) {
        renderPdfPreviews(state.lastResult.file_meta.pdf_previews);
      }
    });
  });

  // AI 모델 & GitHub 업데이트
  $("#aiWarmupBtn").addEventListener("click", warmupSchiftAi);
  $("#updateCheckBtn").addEventListener("click", checkForUpdates);
  $("#installUpdateBtn").addEventListener("click", installUpdate);

  // 복사 & 내보내기
  $("#copyResultBtn").addEventListener("click", copyCurrentResult);
  $("#downloadMappingBtn").addEventListener("click", downloadMappingJson);
  $("#exportCsvMappingBtn").addEventListener("click", downloadMappingCsv);
  $("#downloadFileBtn").addEventListener("click", downloadMaskedFile);

  // 복원 탭
  $("#sendToRestoreBtn").addEventListener("click", () => {
    if (!state.lastResult) return;
    $("#restoreMaskedInput").value = state.lastResult.masked_text || "";
    $("#restoreMappingInput").value = JSON.stringify(state.lastResult.mapping || [], null, 2);
    document.querySelector('.nav-tab[data-tab="restore"]').click();
    showToast("마스킹 결과와 매핑표를 복원 탭으로 옮겼습니다.");
  });
  $("#mappingFileUpload").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    $("#restoreMappingInput").value = await file.text();
    showToast("매핑표 JSON을 불러왔습니다.");
  });
  $("#runRestoreBtn").addEventListener("click", runRestore);
  $("#copyRestoredBtn").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("#restoredOutput").textContent || "");
    showToast("복원된 텍스트를 복사했습니다.");
  });
}

function switchInputMode(mode) {
  state.inputMode = mode;
  $("#inputModeFile").classList.toggle("is-active", mode === "file");
  $("#inputModeText").classList.toggle("is-active", mode === "text");
  $("#fileInputPane").classList.toggle("hidden", mode !== "file");
  $("#textInputPane").classList.toggle("hidden", mode !== "text");
}

function updatePrivacyPill(isCloud) {
  const pill = $("#privacyPill");
  pill.classList.toggle("is-local", !isCloud);
  pill.classList.toggle("is-cloud", isCloud);
  $("#privacyPillText").textContent = isCloud ? "외부 전송 모드 (Schift API)" : "로컬 처리 · 외부 전송 없음";
}

function updateDrawModeUI() {
  const btn = $("#drawBoxToggleBtn");
  btn.classList.toggle("is-active", state.drawBoxMode);
  btn.setAttribute("aria-pressed", String(state.drawBoxMode));
  $("#drawBoxBtnLabel").textContent = state.drawBoxMode ? "직접 박스 그리기 켜짐" : "직접 박스 그리기 꺼짐";
  $("#drawBoxHint").classList.toggle("hidden", !state.drawBoxMode);
  $$(".canvas-wrap").forEach((w) => w.classList.toggle("is-drawing-enabled", state.drawBoxMode));
}

function updateManualBoxControls() {
  const btn = $("#clearManualBoxesBtn");
  const count = state.manualBoxes.length;
  btn.classList.toggle("hidden", count === 0);
  if (count > 0) btn.textContent = `수동 박스 지우기 (${count})`;
}

function updateManualMetric() {
  const totalManual = state.manualSpans.length + state.manualBoxes.length;
  $("#metricManual").textContent = String(totalManual);
}

const BOX_CATEGORY_META = {
  custom: { label: "영역 가림", tag: "영역가림", color: "custom" },
  signature: { label: "서명·도장", tag: "서명·도장", color: "secret" },
  private_person: { label: "이름", tag: "사람", color: "person" },
  private_address: { label: "주소", tag: "주소", color: "address" },
  private_phone: { label: "전화번호", tag: "전화번호", color: "phone" },
  rrn: { label: "주민·외국인번호", tag: "주민번호", color: "rrn" },
  account_number: { label: "계좌번호", tag: "계좌번호", color: "finance" },
};

function extractTextInsideBox(box) {
  const regions = state.lastResult?.file_meta?.ocr_regions || [];
  const hits = [];
  for (const r of regions) {
    if (r.page !== box.page) continue;
    const ox0 = Math.max(box.x0, r.x0);
    const oy0 = Math.max(box.y0, r.y0);
    const ox1 = Math.min(box.x1, r.x1);
    const oy1 = Math.min(box.y1, r.y1);
    if (ox1 <= ox0 || oy1 <= oy0) continue;
    const rHeight = Math.max(0.001, r.y1 - r.y0);
    const yCoverage = (oy1 - oy0) / rHeight;
    if (yCoverage < 0.28) continue;

    // 박스 가로 범위에 해당하는 부분 텍스트만 정밀 추출
    const rWidth = Math.max(0.001, r.x1 - r.x0);
    const startRatio = Math.max(0, Math.min(1, (ox0 - r.x0) / rWidth));
    const endRatio = Math.max(0, Math.min(1, (ox1 - r.x0) / rWidth));
    const text = String(r.text || "");
    if (endRatio - startRatio > 0.82 || text.length <= 2) {
      hits.push({ y: r.y0, x: r.x0, text });
    } else {
      const sIdx = Math.floor(startRatio * text.length);
      const eIdx = Math.ceil(endRatio * text.length);
      const slice = text.slice(sIdx, Math.max(sIdx + 1, eIdx)).trim();
      if (slice) hits.push({ y: r.y0, x: r.x0, text: slice });
    }
  }
  if (!hits.length) {
    const px = Math.round(box.x0 * 100);
    const py = Math.round(box.y0 * 100);
    return `페이지 ${box.page} 영역 (${px}%, ${py}%)`;
  }
  hits.sort((a, b) => (Math.abs(a.y - b.y) < 0.025 ? a.x - b.x : a.y - b.y));
  return hits.map((h) => h.text).join(" ");
}

function formatManualBoxReplacement(box, indexInCat) {
  if (box.replacement && String(box.replacement).trim()) {
    return String(box.replacement).trim();
  }
  const meta = BOX_CATEGORY_META[box.category] || BOX_CATEGORY_META.custom;
  if (state.style === "circle") return "○○○";
  if (state.style === "asterisk") return "***";
  return `[${meta.tag}${indexInCat}]`;
}

function getCombinedMapping() {
  const base = [...(state.lastResult?.mapping || [])];
  const catCounts = {};
  for (const box of state.manualBoxes) {
    const meta = BOX_CATEGORY_META[box.category] || BOX_CATEGORY_META.custom;
    catCounts[box.category] = (catCounts[box.category] || 0) + 1;
    base.push({
      token: formatManualBoxReplacement(box, catCounts[box.category]),
      original: box.originalText || `페이지 ${box.page} 영역`,
      category: box.category || "custom",
      label: meta.label,
      status: "직접 적용",
      source: "manual_box",
    });
  }
  return base;
}

function syncManualBoxesToSummaryAndTable() {
  const summary = state.lastResult?.summary || { total_detected: 0, active_masked: 0, excluded: 0 };
  const boxCount = state.manualBoxes.length;
  $("#metricTotal").textContent = String((summary.total_detected || 0) + boxCount);
  $("#metricActive").textContent = String((summary.active_masked || 0) + boxCount);
  $("#metricExcluded").textContent = String(summary.excluded || 0);
  updateManualMetric();
  renderEntityTable(state.lastResult?.entities || []);
  const combinedMapping = getCombinedMapping();
  $("#downloadMappingBtn").disabled = combinedMapping.length === 0;
}

// ── 텍스트 드래그 직접 가리기 ─────────────────────────────────────────────────

function getOffsetInViewer(viewer, targetNode, targetOffset) {
  let offset = 0;
  const walker = document.createTreeWalker(viewer, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    // 뱃지 텍스트(.pii-tag, .pii-x)는 원문 오프셋 계산에서 제외
    if (node.parentElement?.closest(".pii-tag, .pii-x")) continue;
    if (node === targetNode) {
      return offset + targetOffset;
    }
    offset += node.nodeValue.length;
  }
  return -1;
}

function handleTextSelection() {
  const viewer = $("#annotatedViewer");
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) {
    hideSelectionPopover();
    return;
  }
  const range = sel.getRangeAt(0);
  if (!viewer.contains(range.startContainer) || !viewer.contains(range.endContainer)) {
    hideSelectionPopover();
    return;
  }
  const rawStart = getOffsetInViewer(viewer, range.startContainer, range.startOffset);
  const rawEnd = getOffsetInViewer(viewer, range.endContainer, range.endOffset);
  if (rawStart < 0 || rawEnd <= rawStart) {
    hideSelectionPopover();
    return;
  }
  const fullText = state.lastResult?.original_text || "";
  const chosen = fullText.slice(rawStart, rawEnd);
  if (!chosen.trim()) {
    hideSelectionPopover();
    return;
  }

  // 앞뒤 공백 정리
  const lead = chosen.length - chosen.trimStart().length;
  const trail = chosen.length - chosen.trimEnd().length;
  const start = rawStart + lead;
  const end = rawEnd - trail;
  const clean = fullText.slice(start, end);
  if (!clean) {
    hideSelectionPopover();
    return;
  }

  state.pendingSelection = { start, end, text: clean };
  const rect = range.getBoundingClientRect();
  const pop = $("#selectionPopover");
  $("#selectionPreview").textContent = `"${clean}"`;
  $("#selectionReplacement").value = "";
  pop.classList.remove("hidden");

  const popRect = pop.getBoundingClientRect();
  const top = Math.max(66, rect.top - popRect.height - 10);
  const left = Math.max(12, Math.min(window.innerWidth - popRect.width - 12, rect.left + rect.width / 2 - popRect.width / 2));
  pop.style.top = `${top}px`;
  pop.style.left = `${left}px`;
}

function hideSelectionPopover() {
  $("#selectionPopover").classList.add("hidden");
  state.pendingSelection = null;
}

async function confirmManualTextMask() {
  if (!state.pendingSelection) return;
  const { start, end, text } = state.pendingSelection;
  const category = $("#selectionCategory").value || "custom";
  const replacement = ($("#selectionReplacement").value || "").trim();
  pushHistory();
  state.manualSpans = state.manualSpans.filter((m) => m.end <= start || m.start >= end);
  state.manualSpans.push({ start, end, text, category, replacement: replacement || undefined });
  window.getSelection()?.removeAllRanges();
  hideSelectionPopover();
  await reprocessCurrent(false);
  showToast(`'${text}' 영역을 직접 적용했습니다.`);
}

async function updateManualSpanField(start, end, patch) {
  const target = state.manualSpans.find((m) => m.start === start && m.end === end);
  if (!target) return;
  pushHistory();
  if (patch.category !== undefined) target.category = patch.category;
  if (patch.replacement !== undefined) target.replacement = patch.replacement.trim() || undefined;
  await reprocessCurrent(false);
  showToast("직접 가림 설정을 반영했습니다.");
}

// ── 직접 박스 설정 팝오버 ─────────────────────────────────────────────────────

function openBoxEditPopover(box, isNew, clientX, clientY) {
  state.pendingBoxEdit = { box, isNew, repEdited: Boolean(!isNew && box.replacement) };
  const cat = box.category || $("#drawBoxCategory")?.value || "custom";
  const meta = BOX_CATEGORY_META[cat] || BOX_CATEGORY_META.custom;
  const defaultIdx = state.manualBoxes.filter((b) => b.category === cat).length + (isNew ? 1 : 0);

  $("#boxOriginalInput").value = box.originalText || "";
  $("#boxCategoryInput").value = cat;
  $("#boxReplacementInput").value = box.replacement || `[${meta.tag}${Math.max(1, defaultIdx)}]`;

  // 설정 팝오버가 열려 있는 동안 방금 그린 박스 영역이 화면에 그대로 보이도록 유지
  rerenderManualBoxOverlays();

  const pop = $("#boxEditPopover");
  pop.classList.remove("hidden");
  const popRect = pop.getBoundingClientRect();
  const left = Math.max(14, Math.min(window.innerWidth - popRect.width - 14, clientX + 12));
  const top = Math.max(66, Math.min(window.innerHeight - popRect.height - 14, clientY - popRect.height / 2));
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
  $("#boxReplacementInput").focus();
  $("#boxReplacementInput").select();
}

function hideBoxEditPopover() {
  $("#boxEditPopover").classList.add("hidden");
  state.pendingBoxEdit = null;
  rerenderManualBoxOverlays();
}

function commitBoxEditPopover() {
  if (!state.pendingBoxEdit) return;
  const { box, isNew } = state.pendingBoxEdit;
  const origText = ($("#boxOriginalInput").value || "").trim() || `페이지 ${box.page} 영역`;
  const category = $("#boxCategoryInput").value || "custom";
  const replacement = ($("#boxReplacementInput").value || "").trim();

  pushHistory();
  if (isNew) {
    box.originalText = origText;
    box.category = category;
    box.replacement = replacement;
    state.manualBoxes.push(box);
  } else {
    const existing = state.manualBoxes.find((b) => b.id === box.id);
    if (existing) {
      existing.originalText = origText;
      existing.category = category;
      existing.replacement = replacement;
    }
  }
  hideBoxEditPopover();
  rerenderManualBoxOverlays();
  updateManualBoxControls();
  syncManualBoxesToSummaryAndTable();
  showToast(`'${origText}' 영역을 직접 적용했습니다.`);
}

function cancelBoxEditPopover() {
  hideBoxEditPopover();
}

function updateManualBoxField(boxId, patch) {
  const existing = state.manualBoxes.find((b) => b.id === boxId);
  if (!existing) return;
  pushHistory();
  if (patch.category !== undefined) existing.category = patch.category;
  if (patch.replacement !== undefined) existing.replacement = patch.replacement.trim();
  if (patch.originalText !== undefined) existing.originalText = patch.originalText.trim() || `페이지 ${existing.page} 영역`;
  rerenderManualBoxOverlays();
  syncManualBoxesToSummaryAndTable();
  showToast("직접 박스 설정을 수정했습니다.");
}

async function removeManualSpan(start, end) {
  pushHistory();
  state.manualSpans = state.manualSpans.filter((m) => !(m.start === start && m.end === end));
  await reprocessCurrent(false);
  showToast("직접 가림 항목을 삭제했습니다.");
}

// ── AI 모델 & GitHub 실시간 업데이트 ──────────────────────────────────────────

async function warmupSchiftAi() {
  const btn = $("#aiWarmupBtn");
  btn.disabled = true;
  $("#aiStatusDot").className = "mini-dot is-loading";
  $("#aiStatusLabel").textContent = "모델 준비 중…";
  showToast("Schift 오픈소스 한국어 PII 모델(schift-ko-pii)을 준비합니다…");
  try {
    const res = await fetch("/api/ai/warmup", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "모델 로드 실패");
    renderAiStatus(data.schift_ai);
    showToast(data.ok ? "Schift 로컬 AI 모델이 준비되었습니다." : "AI 모델 준비에 실패해 규칙 엔진을 사용합니다.");
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function checkForUpdates() {
  $("#updateBtnLabel").textContent = "확인 중…";
  $("#updateCheckBtn").disabled = true;
  try {
    const res = await fetch("/api/update/check", { method: "POST" });
    const data = await res.json();
    renderUpdaterStatus(data);
    if (data.update_available) {
      showToast(`새 버전 v${data.latest_version}을 찾았습니다!`);
    } else if (data.error) {
      showToast(data.error);
    } else {
      showToast(`현재 최신 버전(v${data.current_version})을 사용 중입니다.`);
    }
  } catch {
    showToast("업데이트 확인 중 오류가 발생했습니다.");
    $("#updateCheckBtn").disabled = false;
    $("#updateBtnLabel").textContent = "업데이트 확인";
  }
}

async function installUpdate() {
  try {
    const res = await fetch("/api/update/install", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "업데이트 시작 실패");
    renderUpdaterStatus(data);
    showToast("업데이트 설치 파일을 내려받고 있습니다…");
    clearInterval(state.updatePollTimer);
    state.updatePollTimer = setInterval(async () => {
      try {
        const s = await fetch("/api/update/status").then((r) => r.json());
        renderUpdaterStatus(s);
        if (!s.downloading) clearInterval(state.updatePollTimer);
      } catch {
        // 재시작 중 연결 끊김
        clearInterval(state.updatePollTimer);
      }
    }, 800);
  } catch (err) {
    showToast(err.message);
  }
}

// ── 분석 API 호출 ─────────────────────────────────────────────────────────────

async function analyzeText() {
  const text = $("#sourceTextarea").value;
  if (!text.trim()) {
    showToast("분석할 텍스트를 입력해 주세요.");
    return;
  }
  const t0 = performance.now();
  try {
    const res = await fetch("/api/analyze/text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        engine: state.engine === "schift_api" ? "fast" : state.engine,
        mode: state.mode,
        style: state.style,
        enabled_categories: Array.from(state.enabledCategories),
        custom_terms: parseListInput($("#customTermsInput").value),
        allow_terms: parseListInput($("#allowTermsInput").value),
        disabled_span_ids: Array.from(state.disabledSpanIds),
        manual_spans: state.manualSpans,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "분석 실패");
    state.lastResult = data;
    renderResult(data, Math.round(performance.now() - t0));
  } catch (err) {
    showToast(`분석 오류: ${err.message}`);
  }
}

async function uploadAndAnalyzeFile(file) {
  await clearSessionSilent();
  resetManualEdits();
  state.currentFilename = file.name;

  const ext = (file.name.split(".").pop() || "FILE").toUpperCase();
  const isOcrLikely = ["PNG", "JPG", "JPEG", "WEBP", "PDF"].includes(ext);
  $("#uploadedFileExt").textContent = ext;
  $("#uploadedFileName").textContent = file.name;
  $("#uploadedFileSize").textContent = formatBytes(file.size);
  $("#uploadedFileChip").classList.remove("hidden");

  showProcessing(
    isOcrLikely ? "서류를 읽고 개인정보를 탐지하고 있습니다…" : "문서를 분석하고 있습니다…",
    `${file.name} (${formatBytes(file.size)}) · 내 PC 메모리에서 안전하게 처리 중`,
    isOcrLikely
  );

  const form = new FormData();
  form.append("file", file);
  form.append("engine", state.engine);
  form.append("mode", state.mode);
  form.append("style", state.style);
  form.append("enabled_categories", Array.from(state.enabledCategories).join(","));
  form.append("custom_terms", $("#customTermsInput").value);
  form.append("allow_terms", $("#allowTermsInput").value);
  if (state.engine === "schift_api") {
    form.append("schift_api_key", $("#schiftApiKey").value.trim());
    form.append("schift_api_privacy", state.apiPrivacy);
  }

  const t0 = performance.now();
  try {
    const res = await fetch("/api/analyze/file", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "파일 분석 실패");
    state.sessionId = data.session_id || null;
    state.lastResult = data;
    hideProcessing();
    renderResult(data, Math.round(performance.now() - t0));
    showToast(`'${file.name}' 분석 완료 (${data.summary?.total_detected ?? 0}건 탐지)`);
  } catch (err) {
    hideProcessing();
    resetStageToEmpty();
    showToast(`오류: ${err.message}`);
  }
}

async function reprocessCurrent(resetDisabled) {
  if (resetDisabled) state.disabledSpanIds.clear();
  if (state.sessionId) {
    const t0 = performance.now();
    try {
      const res = await fetch(`/api/session/${state.sessionId}/reanalyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          engine: state.engine === "schift_api" ? "fast" : state.engine,
          mode: state.mode,
          style: state.style,
          enabled_categories: Array.from(state.enabledCategories),
          custom_terms: parseListInput($("#customTermsInput").value),
          allow_terms: parseListInput($("#allowTermsInput").value),
          disabled_span_ids: Array.from(state.disabledSpanIds),
          manual_spans: state.manualSpans,
          manual_boxes: state.manualBoxes,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "재분석 실패");
      state.lastResult = data;
      renderResult(data, Math.round(performance.now() - t0));
    } catch (err) {
      showToast(err.message);
    }
  } else if ($("#sourceTextarea").value.trim()) {
    await analyzeText();
  }
}

async function clearSession() {
  if (state.sessionId) {
    await fetch(`/api/session/${state.sessionId}`, { method: "DELETE" }).catch(() => {});
  }
  state.sessionId = null;
  state.currentFilename = null;
  state.lastResult = null;
  resetManualEdits();
  $("#uploadedFileChip").classList.add("hidden");
}

async function clearSessionSilent() {
  if (state.sessionId) {
    await fetch(`/api/session/${state.sessionId}`, { method: "DELETE" }).catch(() => {});
    state.sessionId = null;
  }
}

function resetStageToEmpty() {
  hideProcessing();
  $("#emptyStage").classList.remove("hidden");
  $("#resultWorkspace").classList.add("hidden");
  $("#noticeBanner").classList.add("hidden");
  $("#metricTotal").textContent = "0";
  $("#metricActive").textContent = "0";
  $("#metricManual").textContent = "0";
  $("#metricExcluded").textContent = "0";
  $("#engineBadge").classList.add("hidden");
  $("#copyResultBtn").disabled = true;
  $("#downloadMappingBtn").disabled = true;
  $("#downloadFileBtn").disabled = true;
}

// ── 결과 렌더링 ───────────────────────────────────────────────────────────────

function renderResult(data, elapsedMs) {
  $("#emptyStage").classList.add("hidden");
  $("#processingStage").classList.add("hidden");
  $("#resultWorkspace").classList.remove("hidden");

  const summary = data.summary || { total_detected: 0, active_masked: 0, excluded: 0, by_category: {} };
  const boxCount = state.manualBoxes.length;
  $("#metricTotal").textContent = String(summary.total_detected + boxCount);
  $("#metricActive").textContent = String(summary.active_masked + boxCount);
  $("#metricExcluded").textContent = String(summary.excluded);
  updateManualMetric();

  const engineLabels = {
    fast: "로컬 빠른 엔진",
    schift_ai: "로컬 Schift AI",
    schift_api: "Schift 클라우드 API",
    rapidocr_ko: "무료 로컬 OCR",
    none: "OCR 대기",
  };
  const badge = $("#engineBadge");
  badge.textContent = `${engineLabels[data.engine_used] || data.engine_used} · ${elapsedMs}ms`;
  badge.classList.remove("hidden");

  const notice = $("#noticeBanner");
  if (data.engine_notice) {
    notice.textContent = data.engine_notice;
    notice.classList.remove("hidden");
  } else {
    notice.classList.add("hidden");
  }

  const hasContent = Boolean((data.original_text || "").length || (data.file_meta?.pdf_previews || []).length);
  $("#copyResultBtn").disabled = !(data.original_text || "").length;
  $("#downloadMappingBtn").disabled = !(data.mapping && data.mapping.length);
  $("#downloadFileBtn").disabled = !hasContent;
  const ext = data.file_meta?.ext;
  $("#downloadFileBtn").textContent =
    state.sessionId && ext ? `마스킹 ${ext.toUpperCase().slice(1)} 저장` : "마스킹 TXT 저장";

  // PDF / 이미지 미리보기 & 직접 박스 그리기
  const pdfPreviews = data.file_meta?.pdf_previews || [];
  const pdfCard = $("#pdfPreviewCard");
  if (pdfPreviews.length > 0) {
    const isImage = Boolean(data.file_meta?.is_image);
    const isScannedPdf = Boolean(data.file_meta?.is_scanned_pdf);
    $("#visualPreviewTitle").textContent = isImage
      ? "이미지 영구 리덕션 미리보기 (무료 로컬 OCR)"
      : isScannedPdf
      ? "스캔 PDF 영구 리덕션 미리보기 (무료 로컬 OCR)"
      : "PDF 영구 리덕션 미리보기";
    $("#visualPreviewSub").textContent =
      "기계가 탐지한 항목은 아래에서 클릭해 취소할 수 있고, '직접 박스 그리기'를 켜면 원하는 곳을 드래그해 가릴 수 있습니다.";
    pdfCard.classList.remove("hidden");
    renderPdfPreviews(pdfPreviews);
    updateDrawModeUI();
    updateManualBoxControls();
  } else {
    pdfCard.classList.add("hidden");
  }

  renderLegend(summary.by_category || {});
  renderAnnotatedText(data.original_text || "", data.entities || []);
  $("#maskedOutput").textContent = data.masked_text || "";
  renderEntityTable(data.entities || []);
  applyModeLayout();
}

function applyModeLayout() {
  const split = $("#splitPanels");
  const inspect = $("#inspectPane");
  const masked = $("#maskedPane");
  const table = $("#tablePane");

  if (state.mode === "redact") {
    inspect.classList.remove("hidden");
    masked.classList.remove("hidden");
    split.classList.remove("is-single");
    // 직접 가림 목록은 사용자가 추가/수정한 내용을 항상 확인할 수 있도록 유지
    table.classList.remove("hidden");
  } else if (state.mode === "show") {
    inspect.classList.remove("hidden");
    masked.classList.add("hidden");
    split.classList.add("is-single");
    table.classList.remove("hidden");
  } else {
    inspect.classList.remove("hidden");
    masked.classList.remove("hidden");
    split.classList.remove("is-single");
    table.classList.remove("hidden");
  }
}

function renderLegend(byCategory) {
  const strip = $("#categoryLegend");
  const entries = Object.entries(byCategory);
  if (!entries.length) {
    strip.innerHTML = `<span class="hint-text">탐지된 개인정보가 없습니다. 필요한 글자를 드래그해 직접 가릴 수 있습니다.</span>`;
    return;
  }
  strip.innerHTML = entries
    .map(([cat, count]) => {
      const meta = state.categories[cat] || { label: cat, color: "custom" };
      return `<span class="legend-item cat-${escapeHtml(meta.color)}">${escapeHtml(meta.label)} <strong class="mono">${count}</strong></span>`;
    })
    .join("");
}

function renderAnnotatedText(text, entities) {
  const viewer = $("#annotatedViewer");
  if (!text) {
    viewer.textContent = "";
    return;
  }
  const sorted = [...entities].sort((a, b) => a.start - b.start);
  let html = "";
  let cursor = 0;
  for (const ent of sorted) {
    if (ent.start < cursor) continue;
    html += escapeHtml(text.slice(cursor, ent.start));
    const isManual = ent.source === "manual";
    const cls = `pii-mark cat-${escapeHtml(ent.color || "custom")} ${ent.active ? "" : "is-disabled"} ${isManual ? "is-manual" : ""}`;
    const title = isManual
      ? `직접 지정한 항목 · 클릭하여 삭제 (${ent.label})`
      : ent.active
      ? `클릭하여 가림 취소 (${ent.label} → ${ent.replacement})`
      : `취소된 항목 · 클릭하여 다시 가리기 (${ent.label})`;
    const badgeText = isManual ? `${ent.label}·직접` : ent.label;
    const xGlyph = ent.active ? "✕" : "+";
    html += `<span class="${cls}" data-span-id="${ent.id}" data-manual="${isManual ? "1" : "0"}" data-start="${ent.start}" data-end="${ent.end}" title="${escapeHtml(title)}">${escapeHtml(ent.text)}<span class="pii-tag">${escapeHtml(badgeText)}</span><span class="pii-x">${xGlyph}</span></span>`;
    cursor = ent.end;
  }
  html += escapeHtml(text.slice(cursor));
  viewer.innerHTML = html;

  viewer.querySelectorAll(".pii-mark").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      if (el.dataset.manual === "1") {
        removeManualSpan(Number(el.dataset.start), Number(el.dataset.end));
      } else {
        toggleSpan(Number(el.dataset.spanId));
      }
    });
  });
}

function renderEntityTable(entities) {
  const tbody = $("#entityTableBody");
  const hasAny = entities.length > 0 || state.manualBoxes.length > 0;
  if (!hasAny) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink-3);padding:22px;">탐지된 개인정보가 없습니다. 원문에서 글자를 드래그하거나 이미지에 박스를 그려 직접 가릴 수 있습니다.</td></tr>`;
    return;
  }
  const srcMap = {
    rule: "규칙 엔진",
    schift_ai: "Schift AI",
    column_hint: "표 열 인식",
    custom: "일괄 규칙",
    manual: "직접 드래그",
  };
  const manualCatOptions = [
    ["custom", "사용자 지정"],
    ["private_person", "이름"],
    ["private_address", "주소"],
    ["private_phone", "전화번호"],
    ["rrn", "주민·외국인번호"],
    ["account_number", "계좌번호"],
    ["private_email", "이메일"],
  ];

  const boxCatOptions = [
    ["custom", "영역 가림"],
    ["signature", "서명·도장"],
    ["private_person", "이름"],
    ["private_address", "주소"],
    ["private_phone", "전화번호"],
    ["rrn", "주민·외국인번호"],
    ["account_number", "계좌번호"],
  ];

  const entityRows = entities.map((ent) => {
    const isManual = ent.source === "manual";
    const statusPill = ent.active
      ? `<span class="pill ${isManual ? "pill-navy" : "pill-violet"}">${isManual ? "직접 적용" : "가림 적용"}</span>`
      : `<span class="pill pill-muted">취소됨</span>`;
    const actionBtn = isManual
      ? `<button type="button" class="btn btn-subtle btn-xs tbl-del-manual" data-start="${ent.start}" data-end="${ent.end}">삭제</button>`
      : `<button type="button" class="btn ${ent.active ? "btn-subtle" : "btn-outline"} btn-xs tbl-toggle" data-span-id="${ent.id}">${ent.active ? "가림 취소" : "다시 가림"}</button>`;

    const catCell = isManual
      ? `<select class="inline-select tbl-manual-cat" data-start="${ent.start}" data-end="${ent.end}">${manualCatOptions
          .map(([v, l]) => `<option value="${v}" ${ent.category === v ? "selected" : ""}>${l}</option>`)
          .join("")}</select>`
      : `<span class="cat-badge cat-${escapeHtml(ent.color || "custom")}">${escapeHtml(ent.label)}</span>`;

    const repCell = isManual
      ? `<input type="text" class="inline-input mono tbl-manual-rep" data-start="${ent.start}" data-end="${ent.end}" value="${escapeHtml(ent.replacement)}" title="원하는 치환값으로 수정 후 Enter" />`
      : `<span class="mono" style="color:var(--brand);font-weight:600;">${escapeHtml(ent.replacement)}</span>`;

    return `
      <tr class="${ent.active ? "" : "is-excluded"}">
        <td>${statusPill}</td>
        <td>${catCell}</td>
        <td class="mono">${escapeHtml(ent.text)}</td>
        <td>${repCell}</td>
        <td><span class="hint-text">${escapeHtml(srcMap[ent.source] || ent.source)}</span></td>
        <td>${actionBtn}</td>
      </tr>`;
  });

  const boxCatCounts = {};
  const boxRows = state.manualBoxes.map((box) => {
    boxCatCounts[box.category] = (boxCatCounts[box.category] || 0) + 1;
    const orig = box.originalText || `페이지 ${box.page} 영역`;
    const rep = formatManualBoxReplacement(box, boxCatCounts[box.category]);
    const catSelect = `<select class="inline-select tbl-box-cat" data-box-id="${escapeHtml(box.id)}">${boxCatOptions
      .map(([v, l]) => `<option value="${v}" ${(box.category || "custom") === v ? "selected" : ""}>${l}</option>`)
      .join("")}</select>`;
    const repInput = `<input type="text" class="inline-input mono tbl-box-rep" data-box-id="${escapeHtml(box.id)}" value="${escapeHtml(rep)}" title="원하는 치환값으로 수정 후 Enter" />`;

    return `
      <tr data-box-id="${escapeHtml(box.id)}">
        <td><span class="pill pill-navy">직접 적용</span></td>
        <td>${catSelect}</td>
        <td class="mono">${escapeHtml(orig)}</td>
        <td>${repInput}</td>
        <td><span class="hint-text">직접 박스</span></td>
        <td><button type="button" class="btn btn-subtle btn-xs tbl-del-box" data-box-id="${escapeHtml(box.id)}">삭제</button></td>
      </tr>`;
  });

  tbody.innerHTML = entityRows.concat(boxRows).join("");

  tbody.querySelectorAll(".tbl-toggle").forEach((btn) => {
    btn.addEventListener("click", () => toggleSpan(Number(btn.dataset.spanId)));
  });
  tbody.querySelectorAll(".tbl-del-manual").forEach((btn) => {
    btn.addEventListener("click", () => removeManualSpan(Number(btn.dataset.start), Number(btn.dataset.end)));
  });
  tbody.querySelectorAll(".tbl-manual-cat").forEach((sel) => {
    sel.addEventListener("change", () =>
      updateManualSpanField(Number(sel.dataset.start), Number(sel.dataset.end), { category: sel.value })
    );
  });
  tbody.querySelectorAll(".tbl-manual-rep").forEach((inp) => {
    const commit = () =>
      updateManualSpanField(Number(inp.dataset.start), Number(inp.dataset.end), { replacement: inp.value });
    inp.addEventListener("change", commit);
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
    });
  });
  tbody.querySelectorAll(".tbl-del-box").forEach((btn) => {
    btn.addEventListener("click", () => removeManualBoxById(btn.dataset.boxId));
  });
  tbody.querySelectorAll(".tbl-box-cat").forEach((sel) => {
    sel.addEventListener("change", () => updateManualBoxField(sel.dataset.boxId, { category: sel.value }));
  });
  tbody.querySelectorAll(".tbl-box-rep").forEach((inp) => {
    const commit = () => updateManualBoxField(inp.dataset.boxId, { replacement: inp.value });
    inp.addEventListener("change", commit);
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
    });
  });
}

function removeManualBoxById(boxId) {
  pushHistory();
  state.manualBoxes = state.manualBoxes.filter((b) => b.id !== boxId);
  rerenderManualBoxOverlays();
  updateManualBoxControls();
  syncManualBoxesToSummaryAndTable();
  showToast("직접 가림 박스를 삭제했습니다.");
}

function toggleSpan(spanId) {
  pushHistory();
  if (state.disabledSpanIds.has(spanId)) state.disabledSpanIds.delete(spanId);
  else state.disabledSpanIds.add(spanId);
  reprocessCurrent(false);
}

// ── 이미지/PDF 미리보기 + 직접 박스 그리기 ────────────────────────────────────

function renderPdfPreviews(previews) {
  const grid = $("#pdfPreviewGrid");
  const redactedOnly = state.pdfCompareView === "redacted";
  grid.innerHTML = previews
    .map((p) => {
      const redactedFrame = `
        <div class="pdf-frame">
          <div class="pdf-frame-label">
            <span>페이지 ${p.page} · 영구 검정 리덕션 적용</span>
            <span class="hint-text">드래그로 직접 가리기 가능</span>
          </div>
          <div class="canvas-wrap ${state.drawBoxMode ? "is-drawing-enabled" : ""}" data-page="${p.page}">
            <img src="${p.redacted_png}" alt="가림 처리된 페이지 ${p.page}" draggable="false" />
          </div>
        </div>`;

      if (redactedOnly) {
        return `<div class="pdf-page-pair is-redacted-only">${redactedFrame}</div>`;
      }
      return `
        <div class="pdf-page-pair">
          <div class="pdf-frame">
            <div class="pdf-frame-label"><span>페이지 ${p.page} · 원본</span></div>
            <img src="${p.original_png}" alt="원본 페이지 ${p.page}" style="display:block;width:100%;height:auto;" />
          </div>
          ${redactedFrame}
        </div>`;
    })
    .join("");

  grid.querySelectorAll(".canvas-wrap").forEach(attachBoxDrawer);
  rerenderManualBoxOverlays();
}

function attachBoxDrawer(wrap) {
  const pageNum = Number(wrap.dataset.page || 1);
  let draftEl = null;
  let startX = 0;
  let startY = 0;

  wrap.addEventListener("mousedown", (e) => {
    if (!state.drawBoxMode) return;
    if (e.target.closest(".manual-box-del")) return;
    e.preventDefault();
    const rect = wrap.getBoundingClientRect();
    startX = (e.clientX - rect.left) / rect.width;
    startY = (e.clientY - rect.top) / rect.height;

    draftEl = document.createElement("div");
    draftEl.className = "manual-box is-draft is-live-drag";
    wrap.appendChild(draftEl);

    const onMove = (ev) => {
      const curX = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const curY = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      const x0 = Math.min(startX, curX);
      const y0 = Math.min(startY, curY);
      const w = Math.abs(curX - startX);
      const h = Math.abs(curY - startY);
      draftEl.style.left = `${x0 * 100}%`;
      draftEl.style.top = `${y0 * 100}%`;
      draftEl.style.width = `${w * 100}%`;
      draftEl.style.height = `${h * 100}%`;
    };

    const onUp = (ev) => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (draftEl) draftEl.remove();
      draftEl = null;

      const endX = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const endY = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      const x0 = Math.min(startX, endX);
      const y0 = Math.min(startY, endY);
      const x1 = Math.max(startX, endX);
      const y1 = Math.max(startY, endY);
      if (x1 - x0 < 0.012 || y1 - y0 < 0.012) return;

      const boxCategory = $("#drawBoxCategory")?.value || "custom";
      const newBox = {
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        page: pageNum,
        x0,
        y0,
        x1,
        y1,
        category: boxCategory,
      };
      newBox.originalText = extractTextInsideBox(newBox);
      // 드래그 직후 유형·치환값 세팅 팝오버를 열어 바로 커스터마이징 후 목록에 반영
      openBoxEditPopover(newBox, true, ev.clientX, ev.clientY);
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
}

function rerenderManualBoxOverlays() {
  $$(".canvas-wrap").forEach((wrap) => {
    wrap.querySelectorAll(".manual-box:not(.is-live-drag)").forEach((n) => n.remove());
    const pageNum = Number(wrap.dataset.page || 1);
    const list = [...state.manualBoxes];
    if (state.pendingBoxEdit?.isNew && state.pendingBoxEdit.box) {
      list.push({ ...state.pendingBoxEdit.box, _pending: true });
    }
    for (const box of list) {
      if (box.page !== pageNum) continue;
      const el = document.createElement("div");
      el.className = box._pending ? "manual-box is-draft" : "manual-box";
      el.style.left = `${box.x0 * 100}%`;
      el.style.top = `${box.y0 * 100}%`;
      el.style.width = `${(box.x1 - box.x0) * 100}%`;
      el.style.height = `${(box.y1 - box.y0) * 100}%`;
      if (!box._pending) {
        const meta = BOX_CATEGORY_META[box.category] || BOX_CATEGORY_META.custom;
        el.title = `직접 적용 (${meta.label} · ${box.replacement || "자동"}) — 클릭해 유형·치환값 수정`;
        el.addEventListener("click", (ev) => {
          if (ev.target.closest(".manual-box-del")) return;
          ev.stopPropagation();
          openBoxEditPopover(box, false, ev.clientX, ev.clientY);
        });

        const del = document.createElement("button");
        del.type = "button";
        del.className = "manual-box-del";
        del.textContent = "✕";
        del.title = "이 가림 박스 삭제";
        del.addEventListener("click", (ev) => {
          ev.stopPropagation();
          removeManualBoxById(box.id);
        });
        el.appendChild(del);
      }
      wrap.appendChild(el);
    }
  });
}

// ── 복사 & 내보내기 ───────────────────────────────────────────────────────────

async function copyCurrentResult() {
  if (!state.lastResult) return;
  const content =
    state.mode === "show"
      ? JSON.stringify(state.lastResult.mapping || [], null, 2)
      : state.lastResult.masked_text || "";
  await navigator.clipboard.writeText(content);
  showToast(state.mode === "show" ? "탐지 목록 JSON을 복사했습니다." : "마스킹 결과를 클립보드에 복사했습니다.");
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadMappingJson() {
  if (!state.lastResult) return;
  const base = (state.currentFilename || "document").replace(/\.[^.]+$/, "");
  const payload = {
    created_at: new Date().toISOString(),
    source_file: state.currentFilename || "direct_text",
    style: state.style,
    mapping: getCombinedMapping(),
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
  triggerDownload(blob, `${base}_pii_mapping.json`);
  showToast("매핑표 JSON을 저장했습니다.");
}

function downloadMappingCsv() {
  if (!state.lastResult) return;
  const rows = [["치환값", "원문", "유형", "상태"]];
  for (const m of getCombinedMapping()) {
    rows.push([m.token, m.original, m.label, m.status || "가림 적용"]);
  }
  const csv = "\uFEFF" + rows.map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",")).join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  triggerDownload(blob, "pii_mapping.csv");
  showToast("매핑표 CSV를 저장했습니다.");
}

async function downloadMaskedFile() {
  if (!state.lastResult) return;
  if (state.sessionId) {
    try {
      showToast("마스킹 파일을 생성하고 있습니다…");
      const res = await fetch(`/api/session/${state.sessionId}/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          engine: state.engine === "schift_api" ? "fast" : state.engine,
          mode: state.mode,
          style: state.style,
          enabled_categories: Array.from(state.enabledCategories),
          custom_terms: parseListInput($("#customTermsInput").value),
          allow_terms: parseListInput($("#allowTermsInput").value),
          disabled_span_ids: Array.from(state.disabledSpanIds),
          manual_spans: state.manualSpans,
          manual_boxes: state.manualBoxes,
        }),
      });
      if (!res.ok) throw new Error("파일 생성 실패");
      const blob = await res.blob();
      const base = (state.currentFilename || "document").replace(/\.[^.]+$/, "");
      const ext = state.lastResult.file_meta?.ext || ".txt";
      triggerDownload(blob, `${base}_masked${ext}`);
      showToast(`마스킹된 ${ext.toUpperCase().slice(1)} 파일을 저장했습니다.`);
    } catch (err) {
      showToast(err.message);
    }
    return;
  }

  const base = (state.currentFilename || "masked_text").replace(/\.[^.]+$/, "");
  const blob = new Blob([state.lastResult.masked_text || ""], { type: "text/plain;charset=utf-8" });
  triggerDownload(blob, `${base}_masked.txt`);
  showToast("마스킹 텍스트 파일을 저장했습니다.");
}

// ── 원본 복원 ─────────────────────────────────────────────────────────────────

async function runRestore() {
  const maskedText = $("#restoreMaskedInput").value;
  const mappingRaw = $("#restoreMappingInput").value;
  if (!maskedText.trim() || !mappingRaw.trim()) {
    showToast("마스킹된 텍스트와 매핑표 JSON을 모두 입력해 주세요.");
    return;
  }
  try {
    const parsed = JSON.parse(mappingRaw);
    const mapping = Array.isArray(parsed) ? parsed : parsed.mapping;
    if (!Array.isArray(mapping)) throw new Error("매핑표 JSON 형식이 올바르지 않습니다.");
    const res = await fetch("/api/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ masked_text: maskedText, mapping }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "복원 실패");
    $("#restoredOutput").textContent = data.restored_text || "";
    $("#copyRestoredBtn").disabled = false;
    showToast("원본 텍스트로 복원했습니다.");
  } catch (err) {
    showToast(`복원 오류: ${err.message}`);
  }
}

init();
