"""AI review panel (v4.3, selected images).  Research use only.

Loaded on first use from DicomViewer._toggle_ai_panel(), so the viewer works the
same without it.  This module never imports dicom_viewer: the main window and the
pixel reader are passed in.
"""
from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QColor, QPalette, QPixmap, QTextLayout
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

import ai_export
import ai_provider
import ai_roi
import ai_schema
import ai_usage

_T = {
    "ko": {
        "title": "AI 검토 (연구용)",
        "provider": "처리 방식", "mock": "모의 응답 (전송 없음)", "openai": "OpenAI (외부 전송)", "claude": "Claude (외부 전송)",
        "medgemma": "MedGemma 2 (LM Studio·Unsloth)", "server": "서버 주소", "find": "모델 찾기",
        "model": "모델", "key": "API 키…", "scope": "범위",
        "key_title": "{name} API 키", "key_prompt": "이 프로그램을 닫을 때까지만 메모리에 보관합니다. 파일에 저장하지 않습니다.",
        "scope_current": "현재 영상", "scope_near": "인접 ±N장", "scope_range": "선택 범위",
        "slices": "슬라이스", "window": "윈도",
        "win_current": "현재 화면", "win_soft": "연부조직 40/400", "win_lung": "폐 -600/1500",
        "win_bone": "뼈 400/1800", "win_brain": "뇌 40/80", "win_rgb": "MedGemma RGB (3개 윈도 합성)",
        "purpose": "분석 목적", "purpose_hint": "예: 요관 결석 확인 (환자 정보 입력 금지)",
        "run": "분석", "cancel": "취소", "draft": "판독문 초안 (검토 전)", "findings": "소견 후보",
        "approve": "승인", "exclude": "제외", "hold": "보류", "reset": "위치 되돌리기",
        "idle": "축상 CT 시리즈를 열고 범위를 고른 뒤 분석을 누르세요.",
        "no_series": "활성 패널에 시리즈가 없습니다.",
        "preparing": "영상 변환 중 {v}/{t}", "running": "분석 중…", "cancelling": "취소했습니다. 결과는 적용하지 않습니다.",
        "cancelled": "취소됨", "stale": "검사가 바뀌어 늦게 도착한 결과를 적용하지 않았습니다.",
        "study_changed": "검사가 바뀌어 이전 AI 결과를 지웠습니다.",
        "done": "검토 범위: 전체 {total}장 중 {n}장 (영상 {a}–{b})", "none": "후보가 없습니다. 정상이라는 뜻이 아닙니다.",
        "limits": "제한점: ", "no_location": "위치 없음", "frame": "영상 {n}", "range": " ({a}–{b})",
        "bad": "위치 오류: ", "moved": "위치 수정됨", "priority": "검토순위 {p}",
        "st_pending": "보류", "st_approved": "승인", "st_excluded": "제외",
        "not_shown": "이 시리즈를 표시 중인 패널이 없습니다. 목록에서 시리즈를 다시 여세요.",
        "no_measure": "ROI를 측정할 수 없어 승인하지 않았습니다.",
        "text_only": "위치가 없는 소견입니다. 주석은 만들지 않습니다.",
        "usage": "입력 {i} / 출력 {o} 토큰 (추론 {r}) · {cost} · {s:.1f}초 · 재시도 {k}회",
        "usage_none": "사용량 정보 없음 · {s:.1f}초 · 재시도 {k}회", "usage_partial": " (취소 전까지 집계된 분만)", "usage_mock": "모의 응답 · 비용 없음 · {s:.1f}초", "free": "API 비용 없음",
        "total": "이 검사 합계: {n}회, {cost}", "total_unknown": " + 비용을 모르는 요청 {n}회",
        "cost": "${usd:.4f} (약 {krw:,.0f}원)", "cost_unknown": "비용 알 수 없음",
        "log_failed": "사용량 기록 파일을 쓰지 못했습니다.",
        "need_key": "{name} API 키가 필요합니다. 'API 키…'에 입력하거나 환경변수 {env}를 설정하세요.", "need_model": "모델 이름을 입력하세요.",
        "ids_found": "분석 목적에 환자 식별 정보로 보이는 내용이 있습니다. 지우고 다시 시도하세요: {hits}",
        "e_no_images": "선택한 범위에 영상이 없습니다.", "e_too_many": "한 번에 {max}장까지 분석할 수 있습니다 (선택 {n}장).",
        "e_not_ct": "지금은 CT만 지원합니다 (이 영상: {modality}).", "e_multiframe": "멀티프레임 DICOM은 아직 지원하지 않습니다.",
        "e_color": "컬러 영상은 지원하지 않습니다.", "e_mixed_size": "선택 범위에 크기가 다른 영상이 섞여 있습니다.",
        "e_mixed_orientation": "선택 범위에 방향이 다른 영상이 섞여 있습니다.", "e_not_axial": "지금은 축상(axial) CT만 지원합니다.",
        "e_burned_in": "영상 {n}은 글자가 새겨진 영상으로 표시되어 있어 사용할 수 없습니다.",
        "e_no_pixels": "영상 {n}의 픽셀을 읽지 못했습니다.",
        "w_partial": "전체 {total}장 중 {n}장만 검토합니다.", "w_dup_position": "같은 위치의 영상이 {n}쌍 있습니다.",
        "w_uneven_spacing": "슬라이스 간격이 일정하지 않습니다 ({min:.2f}–{max:.2f} mm). 빠진 영상이 있을 수 있습니다.",
        "w_no_geometry": "위치 정보가 없어 뷰어 순서대로 보냅니다.",
        "p_auth": "API 키가 거부되었거나 이 모델을 쓸 권한이 없습니다.", "p_rate_limit": "요청 한도를 넘었습니다. 잠시 뒤 다시 시도하세요.",
        "p_no_sdk": "Claude SDK가 없습니다. pip install anthropic 을 실행하세요.",
        "finding": "서버에서 모델을 찾는 중…",
        "found": "사용할 모델: {model}", "found_none": "서버에 MedGemma 2가 없습니다. LM Studio나 Unsloth에서 불러온 뒤 '모델 찾기'를 누르세요.",
        "found_blind": "{model}: 서버가 영상 입력을 지원하지 않는다고 표시합니다. LM Studio에서는 모델 파일과 mmproj 파일이 같은 폴더에 있어야 합니다.",
        "not_medgemma": "⚠ 선택한 모델은 MedGemma 2가 아닌 것 같습니다: {model}",
        "p_no_server": "서버에 연결하지 못했습니다. LM Studio나 Unsloth에서 서버를 켰는지, 주소가 맞는지 확인하세요.",
        "p_server_key": "서버가 API 키를 요구합니다. Unsloth는 Settings → API에서 만든 키를 'API 키…'에 입력하세요.",
        "p_lost": "분석 중에 서버와 연결이 끊겼습니다.", "p_bad_url": "서버 주소를 확인하세요. 예: http://127.0.0.1:1234/v1",
        "p_context": "영상이 많아 모델의 컨텍스트 길이를 넘었습니다. 영상 수를 줄이거나 서버에서 컨텍스트 길이를 늘리세요.",
        "p_http": "서버가 요청을 거절했습니다.", "p_network": "연결하지 못했거나 응답이 끊겼습니다. 요청이 처리되어 비용이 발생했을 수 있습니다.",
        "p_refusal": "모델이 답변을 거절했습니다.", "p_incomplete": "응답이 중간에 끊겼습니다. 정상 판정이 아닙니다.",
        "p_bad_response": "응답을 읽을 수 없습니다.", "bad_schema": "응답 형식이 맞지 않아 표시하지 않았습니다: ",
        "failed": "오류: ",
        "pv_title": "전송 전 확인", "pv_image": "영상 {v}/{t}  (뷰어 {n}번)",
        "pv_dest": "전송 대상: {url}\n모델: {model}\n영상 {n}장, {kb:,.0f} KB\n예상 비용: {cost}\n1회 최대: {worst}",
        "pv_price": "단가 기준일 {date}, 환율 1달러 = {krw:,}원",
        "pv_note_openai": "OpenAI는 기본적으로 보낸 내용을 악용 감시용으로 최대 30일 보관합니다. 환자 정보는 보내지 마세요.\n제공사는 이 모델이 CT 같은 전문 의료 영상 해석에 적합하지 않다고 밝히고 있습니다.",
        "pv_note_medgemma": "이 컴퓨터가 아닌 다른 컴퓨터의 서버로 보냅니다. http:// 주소는 암호화되지 않습니다.\nMedGemma는 임상 진단용이 아니며 결과를 직접 확인해야 합니다.",
        "pv_note_claude": "Claude Opus 5.6은 보낸 내용을 30일간 보관하는 것이 필수 조건입니다. 환자 정보는 보내지 마세요.\n제공사는 Claude가 CT·MRI 같은 진단 영상 해석용으로 설계되지 않았다고 밝히고 있습니다.",
        "pv_text": "영상과 함께 보내는 내용 (이것 외에 환자 태그, UID, 파일명은 보내지 않음)",
        "pv_c1": "모든 영상을 넘겨 보았고, 환자를 알아볼 수 있는 글자가 없습니다.",
        "pv_c2": "합성 자료이거나, 외부 전송이 승인된 비식별 자료입니다.",
        "pv_see_all": "끝까지 넘겨 보면 확인란이 켜집니다.", "pv_send": "전송",
    },
    "en": {
        "title": "AI review (research use)",
        "provider": "Provider", "mock": "Mock response (nothing sent)", "openai": "OpenAI (external)", "claude": "Claude (external)",
        "medgemma": "MedGemma 2 (LM Studio, Unsloth)", "server": "Server", "find": "Find models",
        "model": "Model", "key": "API key…", "scope": "Scope",
        "key_title": "{name} API key", "key_prompt": "Kept in memory until the program closes. Never written to a file.",
        "scope_current": "Current image", "scope_near": "Neighbours ±N", "scope_range": "Range",
        "slices": "Slices", "window": "Window",
        "win_current": "As displayed", "win_soft": "Soft tissue 40/400", "win_lung": "Lung -600/1500",
        "win_bone": "Bone 400/1800", "win_brain": "Brain 40/80", "win_rgb": "MedGemma RGB (3 windows)",
        "purpose": "Purpose", "purpose_hint": "e.g. look for ureteral stones (no patient details)",
        "run": "Analyse", "cancel": "Cancel", "draft": "Report draft (not reviewed)", "findings": "Candidate findings",
        "approve": "Approve", "exclude": "Exclude", "hold": "Hold", "reset": "Reset box",
        "idle": "Open an axial CT series, choose a scope and press Analyse.",
        "no_series": "The active panel has no series.",
        "preparing": "Preparing images {v}/{t}", "running": "Analysing…", "cancelling": "Cancelled. The result will not be applied.",
        "cancelled": "Cancelled", "stale": "The study changed, so the late result was not applied.",
        "study_changed": "The study changed; previous AI results were cleared.",
        "done": "Reviewed {n} of {total} images (images {a}–{b})", "none": "No candidates. This does not mean normal.",
        "limits": "Limitations: ", "no_location": "no location", "frame": "image {n}", "range": " ({a}–{b})",
        "bad": "Location error: ", "moved": "box edited", "priority": "review order {p}",
        "st_pending": "On hold", "st_approved": "Approved", "st_excluded": "Excluded",
        "not_shown": "No panel shows this series. Open it again from the list.",
        "no_measure": "The ROI could not be measured, so it was not approved.",
        "text_only": "This finding has no location. No annotation is created.",
        "usage": "{i} in / {o} out tokens (reasoning {r}) · {cost} · {s:.1f} s · {k} retries",
        "usage_none": "No usage reported · {s:.1f} s · {k} retries", "usage_partial": " (counted up to the cancel only)", "usage_mock": "Mock response · no cost · {s:.1f} s", "free": "no API cost",
        "total": "This study: {n} requests, {cost}", "total_unknown": " + {n} of unknown cost",
        "cost": "${usd:.4f} (about KRW {krw:,.0f})", "cost_unknown": "cost unknown",
        "log_failed": "The usage log could not be written.",
        "need_key": "An API key for {name} is required. Enter it with 'API key…' or set {env}.", "need_model": "Enter a model name.",
        "ids_found": "The purpose seems to contain patient identifiers. Remove them and try again: {hits}",
        "e_no_images": "The chosen scope has no images.", "e_too_many": "At most {max} images per request ({n} chosen).",
        "e_not_ct": "Only CT is supported for now (this image: {modality}).", "e_multiframe": "Multi-frame DICOM is not supported yet.",
        "e_color": "Colour images are not supported.", "e_mixed_size": "The chosen images differ in size.",
        "e_mixed_orientation": "The chosen images differ in orientation.", "e_not_axial": "Only axial CT is supported for now.",
        "e_burned_in": "Image {n} is marked as having burned-in text and cannot be used.",
        "e_no_pixels": "The pixels of image {n} could not be read.",
        "w_partial": "Only {n} of {total} images are reviewed.", "w_dup_position": "{n} pairs of images share a position.",
        "w_uneven_spacing": "Slice spacing varies ({min:.2f}–{max:.2f} mm). Images may be missing.",
        "w_no_geometry": "No position information: images are sent in viewer order.",
        "p_auth": "The API key was rejected or may not use this model.", "p_rate_limit": "Rate limit reached. Try again later.",
        "p_no_sdk": "The Claude SDK is missing. Run: pip install anthropic",
        "finding": "Looking for models on the server…",
        "found": "Model to use: {model}", "found_none": "The server has no MedGemma 2. Load it in LM Studio or Unsloth, then press 'Find models'.",
        "found_blind": "{model}: the server says it cannot read images. In LM Studio the model file and the mmproj file must be in the same folder.",
        "not_medgemma": "⚠ The chosen model does not look like MedGemma 2: {model}",
        "p_no_server": "Could not reach the server. Check that it is running in LM Studio or Unsloth and that the address is right.",
        "p_server_key": "The server wants an API key. For Unsloth, create one in Settings → API and enter it with 'API key…'.",
        "p_lost": "The connection to the server was lost during the analysis.", "p_bad_url": "Check the server address, e.g. http://127.0.0.1:1234/v1",
        "p_context": "Too many images for the model's context length. Send fewer, or raise the context length on the server.",
        "p_http": "The server rejected the request.", "p_network": "Could not connect, or the reply was lost. The request may still have been processed and billed.",
        "p_refusal": "The model declined to answer.", "p_incomplete": "The answer was cut off. This is not a normal result.",
        "p_bad_response": "The reply could not be read.", "bad_schema": "The reply does not follow the format and is not shown: ",
        "failed": "Error: ",
        "pv_title": "Check before sending", "pv_image": "Image {v}/{t}  (viewer {n})",
        "pv_dest": "Destination: {url}\nModel: {model}\n{n} images, {kb:,.0f} KB\nEstimated cost: {cost}\nMaximum per attempt: {worst}",
        "pv_price": "Prices as of {date}, 1 USD = {krw:,} KRW",
        "pv_note_openai": "By default OpenAI keeps content for up to 30 days for abuse monitoring. Do not send patient information.\nOpenAI states that the model is not suitable for interpreting specialized medical images such as CT.",
        "pv_note_medgemma": "The images go to a server on another computer. http:// addresses are not encrypted.\nMedGemma is not for clinical diagnosis; its output must be checked.",
        "pv_note_claude": "Claude Opus 5.6 requires that content is retained for 30 days. Do not send patient information.\nAnthropic states that Claude is not designed to interpret diagnostic scans such as CT or MRI.",
        "pv_text": "Text sent with the images (no patient tags, UIDs or file names are sent)",
        "pv_c1": "I have looked at every image and none shows text that identifies the patient.",
        "pv_c2": "This is synthetic data, or de-identified data approved for external transfer.",
        "pv_see_all": "Step through to the last image to enable the boxes.", "pv_send": "Send",
    },
}
_WINDOWS = {"win_current": None, "win_soft": (40, 400), "win_lung": (-600, 1500),
            "win_bone": (400, 1800), "win_brain": (40, 80), "win_rgb": ai_export.MEDGEMMA_RGB}
_SERVICE = {"openai": "OpenAI", "claude": "Claude", "medgemma": "MedGemma 2"}
_ENV = {"openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


class PreviewDialog(QDialog):
    """Shows exactly what will be sent.  Send stays off until every image has been
    shown and both statements are ticked."""

    def __init__(self, request, provider, pricing, tr, cost_text, warnings, parent=None):
        super().__init__(parent)
        self._request, self._tr = request, tr
        self._seen = set()
        self.setWindowTitle(tr("pv_title"))

        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setFixedSize(460, 460)
        self.image.setStyleSheet("background:#000;")
        self.caption = QLabel()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, len(request.images))
        self.slider.setPageStep(1)
        self.slider.valueChanged.connect(self._show)

        s = request.selection
        if provider.free:
            cost = worst = tr("free")
        else:
            cost, worst = map(cost_text, ai_usage.estimate(
                pricing, provider.name, request.model, len(request.images),
                s.width, s.height, ai_provider.MAX_OUTPUT_TOKENS)[1:])
        lines = [tr("pv_dest").format(url=provider.url, model=request.model,
                                      n=len(request.images),
                                      kb=sum(map(len, request.images)) / 1024,
                                      cost=cost, worst=worst)]
        if not provider.free:
            lines.append(tr("pv_price").format(date=pricing["as_of"],
                                               krw=pricing["krw_per_usd"]))
        lines.append(tr("pv_note_" + provider.name))
        info = "\n".join(lines + ["⚠ " + w for w in warnings])
        dest = QLabel(info, wordWrap=True)
        dest.setTextFormat(Qt.TextFormat.PlainText)
        self.text = QPlainTextEdit(provider.sent_text(request))
        self.text.setReadOnly(True)
        self.hint = QLabel(tr("pv_see_all"))
        self.checks = [QCheckBox(tr("pv_c1")), QCheckBox(tr("pv_c2"))]
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("cancel"))
        self.send = buttons.addButton(tr("pv_send"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        left = QVBoxLayout()
        for w in (self.image, self.slider, self.caption):
            left.addWidget(w)
        left.addStretch(1)
        right = QVBoxLayout()
        right.addWidget(dest)
        right.addWidget(QLabel(tr("pv_text"), wordWrap=True))
        right.addWidget(self.text, 1)
        right.addWidget(self.hint)
        for c in self.checks:
            c.setEnabled(False)
            c.toggled.connect(self._refresh)
            right.addWidget(c)
        right.addWidget(buttons)
        box = QHBoxLayout(self)
        box.addLayout(left)
        box.addLayout(right, 1)
        self.resize(980, 600)
        self._show(1)

    def _show(self, number):
        pix = QPixmap()
        pix.loadFromData(self._request.images[number - 1], "PNG")
        self.image.setPixmap(pix.scaled(self.image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        frame = self._request.selection.frames[number - 1]
        self.caption.setText(self._tr("pv_image").format(
            v=number, t=len(self._request.images), n=frame.viewer_index + 1))
        self._seen.add(number)
        self._refresh()

    def _refresh(self):
        seen_all = len(self._seen) == len(self._request.images)
        self.hint.setVisible(not seen_all)
        for c in self.checks:
            c.setEnabled(seen_all)
        self.send.setEnabled(seen_all and all(c.isChecked() for c in self.checks))


class AiPanel(QDockWidget):
    def __init__(self, viewer, read_pixels, language, settings, usage_log,
                 save_settings=lambda patch: None):
        super().__init__(viewer)
        self.viewer, self._read_pixels = viewer, read_pixels
        self._language = language            # callable -> 'ko' | 'en' | ...
        self._usage_log, self._save_settings = usage_log, save_settings
        saved = settings.get("ai_panel")
        self._saved = saved if isinstance(saved, dict) else {}
        self.pricing = ai_usage.load_pricing(settings)
        self._keys = {}                      # provider -> key typed in this session
        self._models = {}                    # provider -> model chosen last
        self._local_models = []              # LocalModel list ...
        self._local_url = None               # ... of this server
        self._shown_provider = None
        self._find_job = None
        self._job = None
        self._request = None                 # request whose results are shown
        self._records = []                   # usage of the open study
        self._status = ("idle", {})
        self._confirm = self._confirm_with_dialog      # replaced in tests

        self.overlay = ai_roi.CandidateOverlay(on_edited=lambda _c: self._refresh_list())
        viewer._ai_overlay = self.overlay

        from ai_worker import AiWorker
        self.worker = AiWorker(self)
        self.worker.done.connect(self._on_done)
        self.worker.progress.connect(self._on_progress)

        self._build()
        self.retranslate()
        self.visibilityChanged.connect(self._on_visibility)

    # ── text ────────────────────────────────────────────────
    def tr(self, key):
        return _T.get(self._language(), _T["en"]).get(key, key)

    def _cost_text(self, usd):
        if usd is None:
            return self.tr("cost_unknown")
        return self.tr("cost").format(usd=usd, krw=usd * self.pricing["krw_per_usd"])

    # ── layout ──────────────────────────────────────────────
    def _build(self):
        self.setObjectName("AiPanel")
        self.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea
                             | Qt.DockWidgetArea.LeftDockWidgetArea)
        body = QWidget()
        self.setWidget(body)
        box = QVBoxLayout(body)
        self.form = form = QFormLayout()
        box.addLayout(form)

        self.provider = QComboBox()
        for name in ai_provider.PROVIDERS:
            self.provider.addItem("", name)
        self.server = QComboBox(editable=True)
        self.server.addItems(ai_provider.LocalProvider.URLS)
        self.server.setCurrentText(str(self._saved.get("server")
                                       or ai_provider.LocalProvider.URLS[0]))
        self.server.activated.connect(self.find_models)
        self.server.lineEdit().returnPressed.connect(self.find_models)
        self.find_button = QPushButton(clicked=self.find_models)
        server_row = QHBoxLayout()
        server_row.addWidget(self.server, 1)
        server_row.addWidget(self.find_button)
        self.model = QComboBox(editable=True)
        self.model.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.key_button = QPushButton(clicked=self._ask_key)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.key_button)
        self.scope = QComboBox()
        for name in ("scope_current", "scope_near", "scope_range"):
            self.scope.addItem("", name)
        self.near = QSpinBox(minimum=1, maximum=49, value=3)
        self.first = QSpinBox(minimum=1, maximum=99999)
        self.last = QSpinBox(minimum=1, maximum=99999)
        slice_row = QHBoxLayout()
        for w in (self.near, self.first, self.last):
            slice_row.addWidget(w)
        self.window_choice = QComboBox()
        for name in _WINDOWS:
            self.window_choice.addItem("", name)
        self.purpose = QLineEdit(maxLength=300)
        pal = self.purpose.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(130, 130, 130))
        self.purpose.setPalette(pal)
        self._labels = {}
        for key, field_ in (("provider", self.provider), ("server", server_row),
                            ("model", model_row),
                            ("scope", self.scope), ("slices", slice_row),
                            ("window", self.window_choice), ("purpose", self.purpose)):
            self._labels[key] = QLabel()
            form.addRow(self._labels[key], field_)

        self.run_button = QPushButton(clicked=self.run)
        self.cancel_button = QPushButton(clicked=self.cancel)
        row = QHBoxLayout()
        row.addWidget(self.run_button)
        row.addWidget(self.cancel_button)
        box.addLayout(row)
        self.status = QLabel(wordWrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.status)

        self._labels["draft"] = QLabel()
        box.addWidget(self._labels["draft"])
        self.draft = QPlainTextEdit(readOnly=True)
        self.draft.setMaximumHeight(150)
        box.addWidget(self.draft)
        self._labels["findings"] = QLabel()
        box.addWidget(self._labels["findings"])
        self.list = QListWidget(wordWrap=True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.list.viewport().installEventFilter(self)
        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.itemClicked.connect(lambda _i: self._on_select())   # go back to it
        box.addWidget(self.list, 1)

        self.buttons = {
            "approve": QPushButton(clicked=lambda: self.set_status(ai_roi.APPROVED)),
            "exclude": QPushButton(clicked=lambda: self.set_status(ai_roi.EXCLUDED)),
            "hold": QPushButton(clicked=lambda: self.set_status(ai_roi.PENDING)),
            "reset": QPushButton(clicked=self.reset_box),
        }
        row = QHBoxLayout()
        for b in self.buttons.values():
            row.addWidget(b)
        box.addLayout(row)
        self.usage = QLabel(wordWrap=True)
        self.usage.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.usage)

        self.provider.currentIndexChanged.connect(self._on_provider)
        self.scope.currentIndexChanged.connect(self._on_scope)
        self.setMinimumWidth(330)
        self._on_provider()

    def retranslate(self, *_):
        self.setWindowTitle(self.tr("title"))
        for key, label in self._labels.items():
            label.setText(self.tr(key))
        for combo in (self.provider, self.scope, self.window_choice):
            for i in range(combo.count()):
                combo.setItemText(i, self.tr(combo.itemData(i)))
        for key, b in self.buttons.items():
            b.setText(self.tr(key))
        self.key_button.setText(self.tr("key"))
        self.find_button.setText(self.tr("find"))
        self.run_button.setText(self.tr("run"))
        self.cancel_button.setText(self.tr("cancel"))
        self.purpose.setPlaceholderText(self.tr("purpose_hint"))
        self._say(self._status[0], **self._status[1])
        self._refresh_list()
        self._sync_controls()

    def _say(self, key, _tail="", **info):
        self._status = (key, dict(info, _tail=_tail))
        self.status.setText(self.tr(key).format(**info) + _tail)

    def _sync_controls(self, *_):
        busy = self._job is not None
        name = self.provider.currentData()
        local = name == "medgemma"
        scope = self.scope.currentData()
        for w in (self.provider, self.scope, self.window_choice, self.purpose,
                  self.near, self.first, self.last):
            w.setEnabled(not busy)
        for w in (self.model, self.key_button):
            w.setEnabled(name != "mock" and not busy)
        for w in (self.server, self.find_button):
            w.setVisible(local)
            w.setEnabled(not busy)
        self._labels["server"].setVisible(local)
        self.near.setVisible(scope == "scope_near")
        self.first.setVisible(scope == "scope_range")
        self.last.setVisible(scope == "scope_range")
        self._labels["slices"].setVisible(scope != "scope_current")
        self.run_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        c = self.overlay.selected
        self.buttons["approve"].setEnabled(c is not None and c.status != ai_roi.APPROVED)
        self.buttons["exclude"].setEnabled(c is not None and c.status != ai_roi.EXCLUDED)
        self.buttons["hold"].setEnabled(c is not None and c.status != ai_roi.PENDING)
        self.buttons["reset"].setEnabled(
            c is not None and c.moved and c.status == ai_roi.PENDING)

    # ── provider, server, model ─────────────────────────────
    def _on_provider(self, *_):
        """Each provider keeps its own model.  A search for the server that was shown
        before is dropped."""
        if self._shown_provider:
            self._models[self._shown_provider] = self._model_id()
        name = self._shown_provider = self.provider.currentData()
        self._stop_finding()
        if name == "medgemma":
            self._fill_models([(m.label, m.id) for m in self._local_models],
                              self._models.get(name) or str(self._saved.get("model") or ""))
        else:
            models = ai_provider.models_for(name, self.pricing)
            self._fill_models([(m, m) for m in models],
                              self._models.get(name) or (models[0] if models else ""))
        self._sync_controls()
        if name == "medgemma" and not self._local_models:
            self.find_models()

    def _fill_models(self, items, current):
        self.model.clear()
        for label, model_id in items:
            self.model.addItem(label, model_id)
        row = self.model.findData(current)
        self.model.setCurrentIndex(row)
        if row < 0:
            self.model.setCurrentText(current)
        self.model.lineEdit().setCursorPosition(0)      # show the start of long names

    def _model_id(self):
        """The list shows readable names; typed text is used as it is."""
        text, row = self.model.currentText().strip(), self.model.currentIndex()
        if self.model.itemText(row) != text:        # typed; names may occur twice
            row = self.model.findText(text)
        return self.model.itemData(row) if text and row >= 0 else text

    def _stop_finding(self):
        if self._find_job is not None:
            self._find_job.cancel()
            self._find_job = None

    def find_models(self, *_):
        if self._job is not None:
            return
        self._stop_finding()
        try:
            provider = self._provider()
        except ai_provider.ProviderError as exc:
            return self._say_error(exc)
        self._say("finding")
        self._find_job = self.worker.start(
            "models", lambda j: provider.models(j.cancelled), provider.url)

    def _on_models(self, job, models, error):
        if job is not self._find_job:
            return
        self._find_job = None
        if error is not None:
            self._local_models, self._local_url = [], None
            return self._say_error(error)
        self._local_models, self._local_url = models, job.payload
        chosen = next((m for m in models if m.id == self._saved.get("model")
                       and job.payload == self._saved.get("server")), None)
        chosen = chosen or ai_provider.pick_medgemma(models)
        self._fill_models([(m.label, m.id) for m in models], chosen.id if chosen else "")
        if chosen is None:
            self._say("found_none")
        elif chosen.vision is False:
            self._say("found_blind", model=chosen.label)
        else:
            self._say("found", model=chosen.label)

    def _say_error(self, error):
        if isinstance(error, ai_provider.ProviderError):
            return self._say("p_" + error.code,
                             _tail=f"\n{error.detail}" if error.detail else "")
        return self._say("failed", _tail=f"{type(error).__name__}: {error}")

    def _on_scope(self, *_):
        panel = self.viewer.viewer_grid.active_panel
        if self.scope.currentData() == "scope_range" and panel and panel.series:
            n = len(panel.series)
            for spin in (self.first, self.last):
                spin.setMaximum(n)
            self.first.setValue(max(1, panel.idx - 4))
            self.last.setValue(min(n, panel.idx + 6))
        self._sync_controls()

    # ── request ─────────────────────────────────────────────
    def _indices(self, panel):
        scope = self.scope.currentData()
        if scope == "scope_current":
            return [panel.idx]
        if scope == "scope_near":
            k = self.near.value()
            return range(max(0, panel.idx - k), min(len(panel.series), panel.idx + k + 1))
        a, b = sorted((self.first.value(), self.last.value()))
        return range(a - 1, min(b, len(panel.series)))

    def _ask_key(self):
        name = self.provider.currentData()
        text, ok = QInputDialog.getText(
            self, self.tr("key_title").format(name=_SERVICE.get(name, name)),
            self.tr("key_prompt"), QLineEdit.EchoMode.Password)
        if ok:
            self._keys[self._key_id()] = text.strip()
            if name == "medgemma":
                self.find_models()

    def _key_id(self):
        """A key for a local server belongs to that address only."""
        name = self.provider.currentData()
        return (name, self.server.currentText().strip()) if name == "medgemma" else name

    def _provider(self):
        name = self.provider.currentData()
        if name == "mock":
            return ai_provider.MockProvider()
        if name == "medgemma":
            return ai_provider.LocalProvider(self.server.currentText(),
                                             self._keys.get(self._key_id()))
        provider = ai_provider.PROVIDERS[name](self._keys.get(name))
        return provider if provider.has_credentials else None

    def _warnings(self, selection, skip=None):
        return [self.tr("w_" + code).format(**info)
                for code, info in selection.warnings if code != skip]

    def run(self, *_):
        if self._job is not None:
            return
        panel = self.viewer.viewer_grid.active_panel
        if panel is None or not panel.series:
            return self._say("no_series")
        try:
            provider = self._provider()
        except ai_provider.ProviderError as exc:
            return self._say_error(exc)
        if provider is None:
            name = self.provider.currentData()
            return self._say("need_key", name=_SERVICE[name], env=_ENV[name])
        if provider.name == "medgemma" and provider.url != self._local_url:
            return self.find_models()        # the list belongs to another server
        model = "mock" if provider.name == "mock" else self._model_id()
        if not model:
            return self._say("found_none" if provider.name == "medgemma" else "need_model")
        self._stop_finding()
        purpose = self.purpose.text().strip()
        hits = ai_export.find_identifiers(purpose, panel._get_ds())
        if hits:
            return self._say("ids_found", hits=", ".join(hits))
        try:
            selection = ai_export.build_selection(panel.series, self._indices(panel))
        except ai_export.ExportError as exc:
            return self._say("e_" + exc.code, **exc.info)
        if provider.name == "medgemma":
            self._saved = {"server": provider.url, "model": model}
            self._save_settings({"ai_panel": self._saved})
        window = _WINDOWS[self.window_choice.currentData()] or (panel.wl, panel.ww)
        request = ai_export.AnalysisRequest(
            selection, [], tuple(window), purpose, model,
            "Korean" if self._language() == "ko" else "English")
        if provider.name == "medgemma":
            request.model_name = next(
                (m.label for m in self._local_models if m.id == model), model)
        total = len(panel.series)

        def prepare(job):
            return ai_export.export_images(
                selection, window, self._read_pixels, job.cancelled,
                lambda v, t: self.worker.report(job, v, t))

        self._say("preparing", v=0, t=len(selection.frames))
        self._job = self.worker.start("prepare", prepare, (request, provider, total))
        self._sync_controls()

    def cancel(self, *_):
        if self._job is None:
            return
        self._job.cancel()
        self._job = None          # its late result is recorded, never shown
        self._say("cancelling")
        self._sync_controls()

    def _confirm_with_dialog(self, request, provider):
        dlg = PreviewDialog(request, provider, self.pricing, self.tr, self._cost_text,
                            self._warnings(request.selection), self.viewer)
        return dlg.exec() == QDialog.DialogCode.Accepted

    def _on_progress(self, job, value, total):
        if job is self._job:
            self._say("preparing", v=value, t=total)

    def _on_done(self, job, result, error):
        if job.kind == "models":
            return self._on_models(job, result, error)
        live = job is self._job and not job.cancelled()
        if job.kind == "prepare":
            if live:
                self._after_prepare(job, result, error)
            return
        request, provider, total = job.payload
        self._record(job, request, provider, result, error)
        if not live:
            return
        self._job = None
        self._sync_controls()
        if not ai_export.selection_is_current(request.selection, self.viewer._series_list):
            return self._say("stale")
        if isinstance(error, ai_provider.ProviderError) and error.code == "cancelled":
            return self._say("cancelled")
        if error is not None:
            return self._say_error(error)
        s = request.selection
        try:
            response = ai_schema.parse_response(
                result.text, request.request_id, request.series_id,
                len(s.frames), s.width, s.height)
        except ai_schema.SchemaError as exc:
            return self._say("bad_schema", _tail=str(exc))
        other = provider.name == "medgemma" and not ai_provider.LocalModel(
            request.model, request.model_name).is_medgemma2
        self._show(request, response, total, request.model_name if other else "")

    def _after_prepare(self, job, images, error):
        request, provider, total = job.payload
        self._job = None
        self._sync_controls()
        if isinstance(error, ai_export.ExportError):
            return self._say("e_" + error.code, **error.info)
        if error is not None or images is None:
            return self._say("failed", _tail=f"{type(error).__name__}: {error}")
        request.images = images
        if provider.external and not self._confirm(request, provider):
            return self._say("cancelled")
        # The preview is modal, but a dropped folder may still have replaced the study.
        if not ai_export.selection_is_current(request.selection, self.viewer._series_list):
            return self._say("stale")
        self._job = self.worker.start(
            "analyze", lambda j: provider.analyze(request, j.cancelled),
            (request, provider, total))
        self._say("running")
        self._sync_controls()

    def _record(self, job, request, provider, result, error):
        partial = False
        if isinstance(error, ai_provider.ProviderError):
            status, usage, retries = error.code, error.usage, error.retries
            partial = error.partial
        elif error is not None:
            status, usage, retries = "error", None, 0
        else:
            status, usage, retries = "ok", result.usage, result.retries
        if job.cancelled():
            status = "cancelled"
        rec = ai_usage.make_record(request, provider.name, status, usage, self.pricing,
                                   job.elapsed, retries, partial, provider.free)
        if provider.name == "mock":
            self.usage.setText(self.tr("usage_mock").format(s=job.elapsed))
            return
        written = ai_usage.append_record(self._usage_log, rec)
        if not ai_export.selection_is_current(request.selection, self.viewer._series_list):
            return            # billed for a study that is no longer open: log only
        self._records.append(rec)
        if usage:
            line = self.tr("usage").format(
                i=usage["input"], o=usage["output"], r=usage["reasoning"],
                cost=self.tr("free") if provider.free else self._cost_text(rec["cost_usd"]),
                s=job.elapsed, k=retries)
            if partial:
                line += self.tr("usage_partial")
        else:
            line = self.tr("usage_none").format(s=job.elapsed, k=retries)
        known = [r["cost_usd"] for r in self._records if r["cost_usd"] is not None]
        line += "\n" + self.tr("total").format(n=len(self._records),
                                              cost=self._cost_text(sum(known)))
        if len(known) < len(self._records):
            line += self.tr("total_unknown").format(n=len(self._records) - len(known))
        if not written:
            line += "\n" + self.tr("log_failed")
        self.usage.setText(line)

    # ── results ─────────────────────────────────────────────
    def _show(self, request, response, total, other_model=""):
        self.clear_results()
        self._request = request
        viewer_numbers = [f.viewer_index + 1 for f in request.selection.frames]
        tail = "".join("\n⚠ " + w for w in self._warnings(request.selection, skip="partial"))
        if other_model:
            tail += "\n" + self.tr("not_medgemma").format(model=other_model)
        if response.limitations:
            tail += "\n" + self.tr("limits") + " / ".join(response.limitations)
        if not response.findings:
            tail += "\n" + self.tr("none")
        self._say("done", total=total, n=len(viewer_numbers),
                  a=min(viewer_numbers), b=max(viewer_numbers), _tail=tail)
        self.draft.setPlainText(response.report_draft)
        candidates = ai_roi.map_findings(response, request.selection)
        candidates.sort(key=lambda c: -(c.finding.priority or 0))
        self.overlay.set_candidates(candidates)
        self._refresh_list()
        self._sync_controls()
        self.viewer.viewer_grid.update()
        self._repaint()

    def clear_results(self):
        """Drop candidates.  Approved ROIs are ordinary annotations and stay."""
        self._request = None
        self.overlay.set_candidates([])
        self.draft.clear()
        self._refresh_list()
        self._sync_controls()
        self._repaint()

    def _on_visibility(self, _visible):
        self.overlay.hidden = self.isHidden()
        self._repaint()

    def _repaint(self):
        for p in self.viewer.viewer_grid.panels:
            p.update()

    def _describe(self, c):
        f = c.finding
        parts = [self.tr("st_" + c.status)]
        if f.priority:
            parts.append(self.tr("priority").format(p=f.priority))
        if c.frame is None:
            parts.append(self.tr("no_location"))
        else:
            where = self.tr("frame").format(n=c.frame.viewer_index + 1)
            if f.frame_range:
                frames = self._request.selection.frames
                a, b = sorted(frames[k - 1].viewer_index + 1 for k in f.frame_range)
                if a != b:
                    where += self.tr("range").format(a=a, b=b)
            parts.append(where if c.box else f"{where}, {self.tr('no_location')}")
        if c.moved:
            parts.append(self.tr("moved"))
        text = f"{f.id}  {f.label}\n{' · '.join(parts)}"
        if f.errors:
            text += "\n⚠ " + self.tr("bad") + "; ".join(f.errors)
        return text

    def _refresh_list(self):
        cands = self.overlay.candidates
        self.list.blockSignals(True)
        if self.list.count() != len(cands):
            self.list.clear()
            for _ in cands:
                self.list.addItem(QListWidgetItem())
            self.list.setCurrentRow(-1)
        for i, c in enumerate(cands):
            self.list.item(i).setText(self._describe(c))
        self.list.blockSignals(False)
        self._fit_rows()
        self._sync_controls()

    def _fit_rows(self):
        """Row heights by hand: the default ones ignore the taller fallback font used
        for Korean, and the second line was cut off."""
        width = max(80, self.list.viewport().width() - 12)
        for i in range(self.list.count()):
            item = self.list.item(i)
            layout = QTextLayout(item.text().replace("\n", "\u2028"), self.list.font())
            layout.beginLayout()
            height = 0
            while (line := layout.createLine()).isValid():
                line.setLineWidth(width)
                height += line.height()
            layout.endLayout()
            item.setSizeHint(QSize(width, int(height) + 12))

    def eventFilter(self, obj, event):
        if obj is self.list.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_rows()
        return False

    def _on_select(self):
        rows = [self.list.row(i) for i in self.list.selectedItems()]
        c = self.overlay.candidates[rows[0]] if rows else None
        self.overlay.selected = c
        if c is not None and c.frame is not None:
            self._go_to(c)
        self._sync_controls()
        self._repaint()

    def _go_to(self, c):
        """Show the candidate's original slice; prefer the active panel."""
        grid = self.viewer.viewer_grid
        order = [grid.active_panel] + [p for p in grid.panels if p is not grid.active_panel]
        for p in order:
            if p is None or not p.series:
                continue
            for i, (path, _ds) in enumerate(p.series):
                if str(path) == c.frame.slice_key:
                    if p.idx != i:
                        p.idx = i
                        p._render()
                    return p
        self.viewer.statusBar().showMessage(self.tr("not_shown"), 6000)
        return None

    def set_status(self, status):
        c = self.overlay.selected
        if c is None or c.status == status:
            return
        if status == ai_roi.APPROVED and c.box:
            panel = self._go_to(c)
            if panel is None:
                return
            if not ai_roi.approve(c, panel):
                self.viewer.statusBar().showMessage(self.tr("no_measure"), 6000)
                return
        else:
            ai_roi.withdraw(c, self.viewer.viewer_grid.panels)
            c.status = status
            if status == ai_roi.APPROVED:
                self.viewer.statusBar().showMessage(self.tr("text_only"), 6000)
        self._refresh_list()
        self._repaint()

    def reset_box(self, *_):
        c = self.overlay.selected
        if c is not None and c.moved and c.status == ai_roi.PENDING:
            c.box = list(c.finding.bbox)
            self._refresh_list()
            self._repaint()

    # ── called by DicomViewer ───────────────────────────────
    def on_study_loaded(self):
        """A folder was opened: drop everything that belongs to another study."""
        current = self.viewer._series_list
        if self._job is not None and not ai_export.selection_is_current(
                self._job.payload[0].selection, current):
            self.cancel()
            self._say("study_changed")
        if self._request is None or not ai_export.selection_is_current(
                self._request.selection, current):
            if self._request is not None:
                self._say("study_changed")
            self.clear_results()
            self._records = []
            self.usage.clear()
