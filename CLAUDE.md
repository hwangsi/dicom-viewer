# Hwang Viewer — Claude Code Context

## 현재 버전
v4.2.1 (2026-12-24)

## 파일
- `dicom_viewer.py` : 뷰어 전체 (5832 lines)
- `ai_*.py` : AI 검토 패널 (연구판 5.0 예정, 아래 절 참고)
- `docs/ROADMAP.md` : 전체 로드맵. 버전과 개발 순서의 기준 (4.x 임상판, 5.0부터 연구판)
- `docs/AI_PLUGIN_ROADMAP.md` : AI 검토 패널의 설계 (좌표 규약, 비용, 안전장치)
- `tests/` : AI 패널 시험 (`python -m unittest discover -s tests`)
- `HwangViewer.spec` : PyInstaller 빌드 스펙 (`HWANG_BUILD_MODE=onedir`이면 폴더형 빌드)
- `build.bat` : 가상환경 생성 + 의존성 설치 + PyInstaller 빌드 자동화 (`build.bat onedir` 지원)
- `.gitattributes` : `*.bat`를 항상 CRLF로 체크아웃 (cmd의 LF 라벨 파싱 문제 방지)

## 이어서 작업하기 (2026-12-26, 브랜치 `AI_plugin`)
전체 계획은 `docs/ROADMAP.md`가 기준이다: 4.x에서 임상 모델을 완성하고, 5.0부터 연구판을 더한다. 이 브랜치는 연구 흐름(로드맵 8절의 흐름 B)을 맡는다. 임상 흐름(4.7~4.9)은 `main` 계열 브랜치에서 진행한다

새 PC 준비: `git clone -b AI_plugin <저장소>` → `python -m venv .venv` → `.venv\Scripts\pip install -r requirements.txt` → 위 시험 실행 (71개 통과가 기준)

끝난 것: 선택 영상 분석(AI 검토 패널). 처리 방식 4개(모의, OpenAI, Claude, MedGemma 2). Mac·Windows 시험과 단일 EXE 실행 확인. MedGemma 2는 합성 CT로 LM Studio(E4B)와 llama-server(E4B, 26B)에서 실제 모델까지 확인

다음 할 일:
1. `origin/main`(v4.6.0)을 이 브랜치에 합침. 시험 병합(2026-12-26)에서 충돌한 파일은 `CLAUDE.md`, `README.md`, `dicom_viewer.py` 세 개. 합친 뒤 AI 패널 시험과 `main`의 시험이 모두 통과해야 하고, 수동 ROI·동기화·영상 복사/저장 회귀를 확인. `APP_VERSION`은 `main`의 값을 따름
2. Unsloth Studio(키 필요)와 다른 PC의 서버 연결 시험
3. 연구 묶음 규격 초안과 Qt 없는 구현 (로드맵 5.2의 앞부분, 합성 자료로 시험)
4. MedGemma 2 위치 정확도: 약 6 mm 합성 결석을 못 맞힘. 실제 비식별 CT로 평가 필요(사용자 승인 뒤). 영상당 토큰(`--image-min-tokens`)과 RGB 윈도의 효과 비교
5. `main`에 확장 지점(로드맵 2절)이 들어오면 `ai_*.py`를 `research/`로 옮겨 5.0으로 이식

하지 않는 것:
- `APP_VERSION`을 4.3으로 올리지 않음. v4.3~v4.6은 `main`에서 이미 다른 기능으로 배포됨. AI 패널은 5.0의 연구판에서 공개
- `dicom_viewer.py`의 연결 지점을 지금보다 늘리지 않음. 코어 파일은 임상 흐름이 맡음
- OpenAI와 Claude 실제 API 시험, 전체 시리즈 분석, 전립선 MRI 다중 시리즈는 뒤로 미룸 (로드맵 6절)

## 타이머 출력 예시
```
[TIMER] 1단계 헤더 스캔:     0.420s  (320개 파일, 320개 성공)
[TIMER] 2단계 시리즈 그룹:   0.003s  (8개 시리즈)
[TIMER] 3단계 썸네일 생성:   2.150s  (8개 시리즈, 평균 0.269s/시리즈)
[TIMER] 4단계 패널 로드:     0.380s
[TIMER] ─────────────────────────────────────────
[TIMER] 전체 로딩:           2.953s  (총 320개 파일, 8시리즈)
```

## 로딩 파이프라인 (`_load_path` 함수, ~line 5209)

### 0단계 — 후보 파일 수집 (`_collect_dicom_candidates`, line 164)
- `os.walk` 한 번으로 수집, 확장자는 대소문자 무시 비교
  - 예전 `rglob("*.dcm") + rglob("*.DCM")`는 Windows(대소문자 무시 glob)에서 모든 파일을 두 번 잡았음 → 스캔 2배 + 슬라이스 중복
- `.dcm`이 있으면 `.dcm`만, 없으면 `_NON_DICOM_EXTS`/`_NON_DICOM_NAMES`(exe, dll, inf, html, DICOMDIR 등)를 뺀 전체
- 점(.)으로 시작하는 파일 제외

### 1단계 — 헤더 스캔 (`_scan_headers`, line 4737)
- 워커 풀(`_get_pool`, line 211)에 배치 단위(4~64개)로 제출, 결과는 입력(경로 정렬) 순서 유지
- `_read_dicom_header()`가 `_is_image_header()`로 비DICOM/DICOMDIR 거부 (force=True가 아무 파일이나 읽어버리는 문제)
- 8개 이하 파일, 또는 워커가 안 떠 있는데 100개 미만이면 메인 프로세스에서 직접 읽음
- 풀이 깨지면(`BrokenProcessPool` 등) 버리고 메인 프로세스로 대체
- 폴더 경로 기반 헤더 캐시 (`_header_cache`)

### 2단계 — 시리즈 그룹핑 ✅ 빠름
- SeriesInstanceUID 기준 그룹핑 + InstanceNumber 정렬

### 3단계 — 썸네일 생성 (`_make_thumbnails`, line 4773) ✅ 병렬
- 워커 풀에서 `_thumbnail_gray8()`(line 107)이 중간 슬라이스를 디코딩해 Grayscale8 bytes 반환
- QPixmap 변환(`_gray8_to_pixmap`)만 메인 스레드

### 4단계 — 패널 로드
- 시리즈 수에 따라 자동 레이아웃 선택 (1x1, 1x2, 2x2, 2x3, 3x3 등)
- 사이드바에 썸네일 + 시리즈 목록 채우기
- `ViewerGrid.load_multi_series()` 호출

## 워커 풀 수명
- 워커 수: `max(2, min(cpu_count, 8))` (Windows는 61개 초과 시 ValueError, 워커당 ~50-100 MB)
- 미리 띄우는 시점: 앱 시작 0.5초 후, Open 대화상자 열 때, 창 위로 드래그 들어올 때 (`_ensure_pool_warm`, 백그라운드 스레드)
- 180초 이상 안 쓰면 종료 (`_trim_idle_pool`, 30초마다 확인) → 판독 중에는 메모리 반환
- 종료 시 `aboutToQuit` → `_shutdown_pools()`

## 스크롤 미리읽기 (DicomPanel)
- `_render()` 성공 후 `_request_prefetch()` → 이벤트 루프가 비면 `_schedule_prefetch()` (line 1659)
- 진행 방향으로 4장, 반대로 2장 (로드 직후 첫 렌더는 ±1장만), DWI b-value 필터 순서 존중
- `ThreadPoolExecutor`(2~4 스레드) — 디코더(openjpeg/libjpeg/numpy)가 GIL을 놓으므로 스레드로 충분
- 캐시: 패널당 40장 또는 192 MB, 현재 슬라이스에서 먼 것부터 제거 (`_cache_put`)
- `self.series`를 바꾸는 곳에서는 반드시 `_reset_pixel_cache()` 호출 (진행 중 prefetch 취소)

## 사용자 데이터 경로 (`_app_data_dir`, line 285)
- `%APPDATA%\HwangViewer\settings.json` — 언어 설정 (옛 위치 `dicom_viewer.py` 옆 `settings.json`은 읽기만 함)
  - one-file EXE에서 `__file__` 옆은 종료 시 삭제되는 임시 폴더라 설정이 저장되지 않았음
- `viewer.log` — `[TIMER]` 로그 (`_log()`, 1 MB 넘으면 `viewer.log.1`로 교체). 창 모드 EXE는 콘솔이 없으므로 여기서 확인
- `crash_log.txt` — 처리 안 된 예외 + faulthandler (`_install_crash_logging`, line 321)
  - 커스텀 `sys.excepthook` 때문에 슬롯 안 예외로 PyQt6가 앱을 abort하지 않음 → 상태바에 안내

## 아키텍처 핵심 사항
- PyQt6 기반 — QPixmap/QImage는 반드시 main thread에서 생성
- 썸네일 병렬화 시: numpy array까지만 thread에서 처리, QPixmap 변환은 main thread
- `multiprocessing.freeze_support()` — 파일 상단(PyQt6 import 전)에서 호출: EXE 워커가 Qt DLL을 로드하지 않음. `main()` 아래에도 남아 있음
- 워커에서 도는 함수(`_read_dicom_header(s)`, `_read_pixel_array`, `_thumbnail_gray8`)는 top-level·Qt 없이 유지 (pickle + 워커에 Qt 없음)
- 명령줄 인자로 경로를 받으면 시작 시 로드 (탐색기에서 exe에 폴더 드롭, 보내기 메뉴)
- 헤더 캐시 `_header_cache`: 같은 폴더 재로드 시 1단계 스킵
- 버전 문자열은 `APP_VERSION` 하나 (창 제목, 로딩 창, About, spec의 파일 버전 정보)

## 주요 클래스 위치

| 클래스 | Line | 역할 |
|--------|------|------|
| `LocaleManager` | 969 | i18n 싱글톤 (한국어, 영어, 스페인어, 일본어) |
| `GroupSyncManager` | 1234 | 멀티패널 슬라이스 동기화 관리 |
| `AutoSizeLabel` | 1413 | 동적 폰트 크기 자동 조정 라벨 |
| `DicomPanel` | 1460 | 단일 슬라이스 뷰어 (W/L, 줌, 팬, 어노테이션) |
| `BValueOverlay` | 3248 | DWI b-value 필터 오버레이 |
| `SyncBadge` | 3342 | 패널별 그룹 동기화 뱃지 (클릭으로 토글) |
| `ViewerGrid` | 3392 | 멀티패널 레이아웃 그리드 |
| `_AreaSelector` | 3940 | ROI 영역 선택 위젯 (Ctrl+Alt+C) |
| `_LayoutPicker` | 4032 | 레이아웃 선택 다이얼로그 |
| `SeriesSidebar` | 4132 | 왼쪽 사이드바 (시리즈 목록 + 썸네일) |
| `LoadingWindow` | 4297 | 4단계 진행 상황 표시 스플래시 화면 |
| `DicomViewer` | 4404 | 메인 윈도우 (QMainWindow) |

## 주요 함수 위치

| 함수 | Line | 역할 |
|------|------|------|
| `_read_dicom_header()` / `_read_dicom_headers()` | 70 / 82 | 워커용 헤더 읽기 (단건 / 배치) |
| `_read_pixel_array()` | 95 | 픽셀 디코딩 + Rescale (패널, prefetch, 썸네일 공용) |
| `_thumbnail_gray8()` | 107 | 썸네일용 Grayscale8 bytes (워커) |
| `_collect_dicom_candidates()` | 164 | 후보 파일 수집 |
| `_get_pool()` / `_ensure_pool_warm()` / `_trim_idle_pool()` | 211~ | 워커 풀 생성 / 미리 띄우기 / 유휴 종료 |
| `_app_data_dir()` / `_log()` / `_install_crash_logging()` | 285 / 299 / 321 | 사용자 폴더, 로그, 크래시 로그 |
| `DicomPanel.load_series()` | 1526 | 패널에 시리즈 로드, 픽셀 캐시·W/L 초기화 |
| `DicomPanel._get_pixel()` | 1590 | 캐시 → prefetch 결과 → 디스크 순으로 픽셀 확보 |
| `DicomPanel._schedule_prefetch()` | 1659 | 주변 슬라이스 미리읽기 |
| `DicomPanel._render()` | 1709 | 현재 슬라이스 QPixmap 렌더 |
| `ViewerGrid.load_multi_series()` | 3683 | 여러 패널에 시리즈 분배 |
| `DicomViewer._scan_headers()` | 4737 | 1단계 헤더 스캔 |
| `DicomViewer._make_thumbnails()` | 4773 | 3단계 144×144 썸네일 (병렬) |
| `DicomViewer._load_path()` | 5209 | 4단계 로딩 파이프라인 오케스트레이터 |

## v4.1 주요 신기능 (v3.1 대비)

- **멀티패널 그리드** — ViewerGrid: 1×1~3×3 레이아웃, 자동 선택 + 수동 선택(_LayoutPicker)
- **SeriesSidebar** — 왼쪽 사이드바에 시리즈 목록 + 썸네일, 더블클릭으로 패널 로드
- **LoadingWindow** — 4단계 진행 스플래시 화면 (stage별 프로그레스바)
- **GroupSyncManager + SyncBadge** — 멀티패널 슬라이스 동기화, 클릭으로 그룹 토글
- **BValueOverlay** — DWI 멀티-b-value 자동 감지 + 필터 드롭다운
- **어노테이션** — 거리 측정(캘리퍼), 화살표, 텍스트, ROI 통계; 드래그 이동
- **_AreaSelector** — Ctrl+Alt+C로 ROI 직사각형 선택 → 클립보드 복사
- **i18n** — LocaleManager: 한국어/영어/스페인어/일본어 지원
- **크로스 레퍼런스** — 멀티패널 클릭 시 십자선 동기화
- **패닝 모드(P)** — Shift+드래그로 패널 위치 조정 (간격/오버랩)
- **레이아웃 상태 유지** — 레이아웃 변경 시 W/L·줌·어노테이션 상태 복원

## AI 검토 패널 (연구판 5.0 예정, `docs/AI_PLUGIN_ROADMAP.md`)
- `DicomViewer._toggle_ai_panel()`이 처음 눌릴 때만 `ai_panel`을 import. ai_* 가 없거나 깨져도 뷰어는 동작해야 함
- 의존 방향: ai_panel → (ai_roi, ai_worker, ai_provider) → (ai_export, ai_schema, ai_usage). ai_* 는 `dicom_viewer`를 import하지 않음 (`__main__`으로 실행되어 중복 로드됨)
- `ai_schema`/`ai_export`/`ai_provider`/`ai_usage`는 Qt 없이 유지
- 후보 상자는 `win._ai_overlay`(CandidateOverlay)에만 있고 `panel._annotations`에 넣지 않음 → 그룹 동기화·DWI 전파·CLR 대상이 아님. 승인할 때만 일반 ROI로 추가
- DicomPanel 연결 지점: `_paint_annotations`, `_annotation_move`, `_annotation_release`, `mousePressEvent`
- 좌표: bbox는 전송 영상의 픽셀 경계 [x, y, w, h]. 리사이즈·크롭·반전 없이 보내므로 원본 좌표와 같음. 잘못된 좌표는 잘라 맞추지 않고 오류로 표시
- 프레임은 공간 순서로 보내고 `Selection.frames` 표로 원본에 되돌림 (번호 계산 금지)
- 결과 적용 전 `selection_is_current()`로 같은 검사인지 확인 (경로 + SOPInstanceUID)
- 제공자 4개 (`ai_provider.PROVIDERS`): `mock`, `openai`, `claude`, `medgemma`. 어떤 제공자든 `ProviderResult.text`는 `ai_schema` 형식이어야 함
- `openai`: Responses API, 표준 라이브러리만 사용, `store: false`. 취소해도 요청은 끝까지 두고 실제 사용량을 기록
- `claude`: Messages API, `claude-opus-5-6`, 공식 `anthropic` SDK (`ClaudeProvider` 안에서만 import). 재시도는 SDK가 하므로 루프를 만들지 않음
- `medgemma` (`LocalProvider`): LM Studio·Unsloth·llama-server의 `/v1/chat/completions`. 좌표를 0-1000 `[y0, x0, y1, x1]`로 받아 `to_contract()`에서 픽셀로 변환. 취소하면 소켓을 닫아 서버도 멈춤. 프록시·리다이렉트 없음
  - LM Studio의 `/v1/models`는 이름이 해시로 나올 수 있어 `/api/v1/models`를 먼저 읽음. MedGemma 2가 없으면 다른 모델을 자동 선택하지 않음
  - `external`은 주소가 루프백이 아닐 때 True → 그때만 `PreviewDialog`
- Claude는 `stop_reason`이 `end_turn`일 때만 결과로 사용. `refusal`, `max_tokens`, `schema_enforcement_failed`는 오류로 표시
- 다른 모델로 넘기는 `fallbacks`는 쓰지 않음: 연구 비교에서 어느 모델의 답인지 섞이지 않게 하기 위함
- `base_url` 고정, 리다이렉트 금지: 미리보기에 표시한 곳 외에는 영상을 보내지 않음
- 외부 전송은 `PreviewDialog` 확인을 거친 뒤에만. API 키는 메모리에만 두고 로그·설정에 쓰지 않음
- 시험: `python -m unittest discover -s tests` (합성 CT, 네트워크 불필요). 손으로 열어 볼 자료: `python tests/synth.py <폴더>`

## 실행 환경
- Windows (개발/배포 대상)
- Python 3.10+
- `pip install pydicom pyqt6 numpy pylibjpeg`

## 배포
- `build.bat` 실행: 가상환경 생성 → 의존성 설치 → PyInstaller 빌드
- `HwangViewer.spec` 기준 단독 EXE 생성 (~56 MB, 그중 약 10 MB는 `anthropic` SDK)
- `build.bat onedir`: `dist\HwangViewer\` 폴더 + `dist\HwangViewer-win64.zip` (실행 시 %TEMP% 압축 해제가 없어 시작이 빠름)
- UPX 끔 (Qt DLL UPX 압축은 백신 오탐·시작 지연의 흔한 원인)
- Windows 파일 버전 정보: spec이 `APP_VERSION`을 읽어 생성
- Hidden imports: pydicom, pydicom.pixels.decoders.*, pylibjpeg, libjpeg, openjpeg, numpy
- Excludes: tkinter, matplotlib, scipy, pandas, PIL, PySide6, PyQt5
- C extension / .pyd 추가 시 spec 파일도 같이 수정 필요
