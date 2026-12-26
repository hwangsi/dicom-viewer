# Hwang Viewer — Claude Code Context

## 현재 버전
v4.8.1 (2026-12-26) — 초음파 익명화 사본(영상 바깥을 지우고 확인 창에서 본 것만). 그 전: 컬러 영상, 다중 프레임과 클립 재생, 초음파 거리는 v4.8.0, 스터디 목록·폴더 계층·색인 내보내기/가져오기·뷰어 스터디 탭은 v4.3.0, 컬렉션은 v4.4.0, 익명화 사본은 v4.5.0, 연구·교육 컬렉션(입력 칸, 진단 가리기, 검사 목록 저장)은 v4.6.0, 검사 내보내기(DICOMDIR, NIfTI)와 저장된 필터는 v4.7.0

버전과 개발 순서의 기준은 `docs/ROADMAP.md`다. `main` 계열 브랜치는 그 문서 8절의 **흐름 A(임상)** 를 맡는다: 모델 호출, 네트워크, 연구 모드 화면을 코어에 만들지 않고, 새 패키지를 넣지 않는다. 버전을 마치면 그 문서의 1절 표와 7절도 고친다

## 파일
- `dicom_viewer.py` : 메인 창과 뷰어 (6763 lines). `__main__`으로 실행되므로 다른 모듈이 여기서 import할 수 없음
- `hv_dicom.py` : Qt 없는 DICOM 헬퍼 (헤더·픽셀·프레임 읽기, W/L 적용, 썸네일, 두 점 사이의 축척, 후보 파일 수집, 태그 텍스트). 워커 프로세스가 import하는 모듈
- `hv_jpeg.py` : 8비트 JPEG를 Qt로 푸는 pydicom 해독기 (Qt 사용, 뷰어 프로세스 전용. 워커는 pylibjpeg를 그대로 쓴다)
- `hv_library.py` : 스터디 라이브러리 색인 (SQLite, Qt 없음)
- `hv_collection.py` : 컬렉션 폴더 — 이름 규칙, `collection.json`, 용도별 입력 칸의 정의(`FIELDS`), 복사 (Qt·DB 없음)
- `hv_anonymize.py` : 익명화 사본 — PS3.15 표, 데이터셋 정리, 글자 찍힌 영상 거르기, 초음파 화면에서 영상 바깥 지우기, 남은 정보 검사 (Qt·DB 없음, 워커에서 실행)
- `hv_export.py` : 검사 내보내기 — DICOMDIR 폴더(목록 파일을 직접 쓴다), NIfTI 폴더와 `series.csv` (Qt·DB 없음, 읽고 쓰는 부분은 워커에서 실행)
- `hv_nifti.py` : 시리즈 하나를 NIfTI-1 볼륨으로 (Qt·DB 없음, 워커에서 실행)
- `hv_xlsx.py` : 표 하나를 `.xlsx`로 (표준 라이브러리만 사용; 글자는 글자 칸, 정수는 숫자 칸이라 Excel이 번호를 바꾸지 않음)와 CSV 칸 다듬기(`csv_cell`). 연결표와 검사 목록에 사용
- `hv_library_ui.py` : 라이브러리 화면 (`LibraryPage`, `LibraryScanner`, `CollectionCopier`, 문자열 표 `STRINGS`)
- `hv_review_ui.py` : 초음파 익명화 사본을 만들기 전에 지운 결과를 보여 주고 확인받는 창 (`ReviewDialog`)
- `tests/` : `python -m unittest discover -s tests` — 합성 DICOM만 사용 (`tests/make_dicom.py`). `test_library.py`(색인), `test_library_ui.py`(라이브러리 화면), `test_collections.py` / `test_collections_ui.py`(컬렉션; 휴지통은 `page._trash`를 바꿔 끼우고 저장 위치는 임시 폴더를 넘긴다 — 실제 휴지통·문서 폴더를 건드리지 말 것), `test_anonymize.py`(파일 하나의 익명화), `test_anon_collections.py`(익명화 컬렉션과 연결표), `test_fields.py`(연구·교육 컬렉션의 입력 칸: 병합, 색인, 익명화 사본으로 옮기기, 화면, 진단 가리기), `test_nifti.py`(볼륨의 위치·값·확산 정보·빼는 이유; 결과를 시험 안의 작은 해석기로 읽는다), `test_export.py`(DICOMDIR과 NIfTI 폴더, 워커, 중지·오류), `test_export_ui.py`(내보내기 창과 메뉴; `export_home`을 임시 폴더로 정해 둔다), `test_workers.py`(강제 종료 뒤 워커가 끝나는지), `test_viewer_tabs.py`(실제 메인 창의 탭; `LOCALAPPDATA`/`APPDATA`를 임시 폴더로 돌려 놓고 띄움), `test_ultrasound.py`(색 공간, 프레임, 썸네일, 거리; Qt 없음), `test_jpeg.py`(Qt 해독기: 색 판정마다 pylibjpeg와 비교), `test_review_ui.py`(초음파 확인 창과 그 앞뒤의 복사), `test_clips.py`(실제 메인 창: 화면·복사·저장한 그림의 색, 프레임 넘기기, 재생과 막대, 동기화). 실제 창을 띄우는 시험은 `LocaleManager.instance()._lang`을 `ko`로 정해 PC의 언어에 매이지 않게 한다
- `docs/ROADMAP.md` : 개발 로드맵 (버전별 범위와 완료 기준, 임상·연구 두 흐름의 분담)
- `HwangViewer.spec` : PyInstaller 빌드 스펙 (`HWANG_BUILD_MODE=onedir`이면 폴더형 빌드)
- `build.bat` : 가상환경 생성 + 의존성 설치 + PyInstaller 빌드 자동화 (`build.bat onedir` 지원)
- `.gitattributes` : `*.bat`를 항상 CRLF로 체크아웃 (cmd의 LF 라벨 파싱 문제 방지)

## 타이머 출력 예시
```
[TIMER] 1단계 헤더 스캔:     0.420s  (320개 파일, 320개 성공)
[TIMER] 2단계 시리즈 그룹:   0.003s  (8개 시리즈)
[TIMER] 3단계 썸네일 생성:   2.150s  (8개 시리즈, 평균 0.269s/시리즈)
[TIMER] 4단계 패널 로드:     0.380s
[TIMER] ─────────────────────────────────────────
[TIMER] 전체 로딩:           2.953s  (총 320개 파일, 8시리즈)
```

## 로딩 파이프라인 (`_load_path` → `_load_candidates` → `_load_into_tab`, ~line 5741)

`_load_path(path)`는 0단계(후보 수집)만 하고 `_load_candidates(candidates, cache_key, source)`가 재진입을 막은 뒤 `_load_into_tab`에서 1~4단계를 돈다.
1단계(헤더 스캔)가 성공한 뒤에야 들어갈 탭을 정하고 화면을 바꾼다 — 그때까지 사용자는 보던 화면을 그대로 본다. `source`가 이미 열린 탭과 같고 파일 수도 같으면 다시 읽지 않고 그 탭으로 간다.
라이브러리에서 스터디를 열 때는 색인이 준 파일 목록으로 `_load_candidates`를 바로 부른다 (0단계 없음).

### 0단계 — 후보 파일 수집 (`_collect_dicom_candidates`, hv_dicom.py:486)
- `os.walk` 한 번으로 수집, 확장자는 대소문자 무시 비교
  - 예전 `rglob("*.dcm") + rglob("*.DCM")`는 Windows(대소문자 무시 glob)에서 모든 파일을 두 번 잡았음 → 스캔 2배 + 슬라이스 중복
- `.dcm`이 있으면 `.dcm`만, 없으면 `_NON_DICOM_EXTS`/`_NON_DICOM_NAMES`(exe, dll, inf, html, DICOMDIR 등)를 뺀 전체
- 점(.)으로 시작하는 파일 제외

### 1단계 — 헤더 스캔 (`_scan_headers`, line 5243)
- 워커 풀(`_get_pool`, line 83)에 배치 단위(4~64개)로 제출, 결과는 입력(경로 정렬) 순서 유지
- `_read_dicom_header()`가 `_is_image_header()`로 비DICOM/DICOMDIR 거부 (force=True가 아무 파일이나 읽어버리는 문제)
- 8개 이하 파일, 또는 워커가 안 떠 있는데 100개 미만이면 메인 프로세스에서 직접 읽음
- 풀이 깨지면(`BrokenProcessPool` 등) 버리고 메인 프로세스로 대체
- 헤더 캐시 (`_header_cache`): 키는 폴더 경로, 라이브러리에서 연 스터디는 `study:<uid>@<root_id>`. 최근 6개만 유지 (LRU, `_HEADER_CACHE_MAX`)

### 2단계 — 시리즈 그룹핑 ✅ 빠름
- SeriesInstanceUID 기준 그룹핑 + InstanceNumber 정렬, 다중 프레임 파일은 `images_of()`로 프레임마다 한 항목으로 펼친다 (아래 "다중 프레임과 클립")

### 3단계 — 썸네일 생성 (`_make_thumbnails`, line 5279) ✅ 병렬
- 워커 풀에서 `_thumbnail()`(hv_dicom.py:390)이 가운데 영상(클립이면 가운데 프레임)을 디코딩해 `(폭, 높이, bytes)` 반환. 컬러면 화소당 3바이트, 아니면 1바이트
- QPixmap 변환(`_thumb_pixmap`, `hv_library_ui.as_image`)만 메인 스레드

### 4단계 — 패널 로드
- 시리즈 수에 따라 자동 레이아웃 선택 (1x1, 1x2, 2x2, 2x3, 3x3 등)
- 사이드바에 썸네일 + 시리즈 목록 채우기
- `ViewerGrid.load_multi_series()` 호출

## 워커 풀 수명
- 워커 수: `max(2, min(cpu_count, 8))` (Windows는 61개 초과 시 ValueError, 워커당 ~50-100 MB)
- 미리 띄우는 시점: 앱 시작 0.5초 후, Open 대화상자 열 때, 창 위로 드래그 들어올 때 (`_ensure_pool_warm`, 백그라운드 스레드)
- 180초 이상 안 쓰면 종료 (`_trim_idle_pool`, 30초마다 확인) → 판독 중에는 메모리 반환
- 종료 시 `aboutToQuit` → `_shutdown_pools()`
- 강제 종료되면 워커가 스스로 끝난다 (`hv_dicom._end_with_parent`, 풀의 initializer). 그렇지 않으면 워커가 끝없이 일을 기다려 EXE가 잠기고 `_MEI` 폴더도 남는다. 쓰던 파일은 도중에 끊기므로, 워커가 쓰는 것은 다 됐는지 알아볼 수 있어야 한다 (임시 이름으로 쓰고 바꾸기, 맨 나중에 쓰는 `DICOMDIR`)

## 스크롤 미리읽기 (DicomPanel)
- `_render()` 성공 후 `_request_prefetch()` → 이벤트 루프가 비면 `_schedule_prefetch()` (line 1976)
- 진행 방향으로 4장, 반대로 2장 (로드 직후 첫 렌더는 ±1장만), DWI b-value 필터 순서 존중
- `ThreadPoolExecutor`(2~4 스레드). openjpeg, pylibjpeg-libjpeg, RLE는 푸는 동안 GIL을 놓지 않는다 (놓는다고 적혀 있었지만 노트북에서 재 보니 아니었다). 낱장을 넘길 때는 괜찮지만 클립은 창이 멈추므로 `_read_ahead`가 나눈다 (아래 "재생")
- 캐시: 패널당 40장 또는 192 MB, 현재 슬라이스에서 먼 것부터 제거 (`_cache_put`, `_trim_cache`). 재생 중에는 앞으로 8장(`_PREFETCH_PLAYING`)을 미리 읽고, 미리 읽어 둔 프레임도 이 한도에 넣어 센다
- `self.series`를 바꾸는 곳에서는 반드시 `_reset_pixel_cache()` 호출 (진행 중 prefetch 취소)

## 컬러, 다중 프레임과 클립 (v4.8)

### 화소 (`hv_dicom.py`)
- `_read_pixel_array`가 돌려주는 것은 둘 중 하나다: 회색은 rescale을 적용한 float32 (행, 열), 컬러는 uint8 (행, 열, 3) RGB. 화면에는 `windowed()`를 거친 것이 나간다. **화소를 새로 쓰는 코드는 두 경우를 모두 다뤄야 한다.** 숫자가 필요하면 `luminance()`(ROI 통계가 쓴다)
- RGB와 YBR의 변환은 pydicom이 한다. 팔레트는 `_palette`의 표로 우리가 바꾼다. 8비트보다 깊은 컬러는 8비트로 줄이고, pydicom이 바꾸지 않는 `YBR_PARTIAL_*`은 밝기만 회색으로 보인다
- 컬러의 W/L은 `AS_STORED`(127.5, 255)에서 시작하고 그때는 값을 건드리지 않는다. 회색 8비트 초음파도 같다. 회색과 컬러가 섞인 시리즈에서는 W/L이 회색 영상에만 걸린다 (`_window_applies`)
- **JPEG (`hv_jpeg.py`)**: 뷰어 프로세스에서는 pydicom의 JPEG Baseline/Extended 해독기를 `decode_frame`으로 바꿔 끼운다 (`DicomViewer.__init__` → `install()`). pylibjpeg는 노트북에서 1280×1024 한 장에 0.1초가 걸리고 그동안 GIL을 잡고 있다
  - Qt(libjpeg-turbo)는 색을 스스로 정한다. 그래서 `_look_at`으로 파일의 표시(JFIF, Adobe)를 읽어 pydicom의 판정과 같을 때만 맡긴다. 표시가 없는 RGB는 Adobe 표시를 끼워 넣어 알려 준다. 서로 어긋나는 파일, 12비트, 잘린 파일은 pylibjpeg로 간다 — 잘린 파일을 Qt에 주면 나머지를 회색으로 채우고 성공했다고 한다
  - 값은 최대 3 다르다 (손실 압축의 반올림). 워커에서 만드는 NIfTI와 첫 썸네일은 pylibjpeg의 값이다
- MPEG-2, H.264, H.265는 디코더가 없다 (`is_video` → 패널에 `panel_video`). 그 밖에 읽지 못한 영상은 `panel_unreadable`

### 프레임
- 시리즈 목록 `[(경로, 헤더), …]`에 프레임 하나가 한 항목으로 들어간다. 헤더 자리에는 `Frame`이 온다: 그 프레임의 값(위치, 간격, W/L, rescale, b-value)이 있으면 그것을, 없으면 파일의 값을 준다. pydicom `Dataset`이 아니므로 `get`, `in`, 속성 읽기, `data_element`만 된다
- **경로는 이제 영상 하나를 가리키지 못한다.** 영상이나 프레임을 가리키는 키는 `image_key()`(`경로`, 다중 프레임은 `경로#프레임`), 화소를 읽을 때는 `_pixel_args()`를 쓴다
- **클립** = 프레임마다 위치도 b-value도 다르지 않은 다중 프레임 파일(`is_clip`). 하나라도 다르면(enhanced CT·MR) 슬라이스 더미이고, 이때는 보통 시리즈와 똑같이 동작한다
- "영상"은 낱장 하나 또는 클립 하나다. `Img n / N`, 사이드바의 장수, `PgUp`/`PgDn`은 영상을 세고, 휠과 방향키는 프레임을 센다 (`_starts`, `_image_no`, `_index_after`). `self.series`를 바꾸면 `_index_images()`도 부를 것
- 한 프레임만 읽는 길: 헤더를 읽을 때 화소 항목의 위치를 `ds.pixels_at`에 적어 두고, `Frame.source`(압축 방식, 위치, 화소 옵션, 팔레트, rescale)를 넘겨 헤더를 다시 읽지 않는다. 프레임 4,725장짜리 파일은 헤더를 읽는 데만 1.9초가 걸리기 때문이다. 그 자리에 화소 항목이 없으면(deflated, 그 사이 바뀐 파일) pydicom으로 처음부터 읽는다
- 이상한 헤더 때문에 파일이 목록에서 빠지면 안 된다: `images_of`는 예외가 나면 파일을 낱장 하나로 돌려준다

### 재생 (`_ClipPlayer`, `_ClipBar`)
- **디코딩이 끝난 프레임만 보여 준다** (`is_ready`) → 재생 때문에 창이 멈추지 않는다. 그리기가 늦으면 프레임을 건너뛰어 속도를 지키고, 디코딩이 늦으면 느리게 모두 보여 준다. 속도는 파일의 값, 없으면 초당 15장
- 미리읽기는 `_read_ahead`: 보통은 스레드, 느린 압축(`is_slow`: 비압축과 Qt가 푸는 JPEG가 아닌 것)의 클립은 떠 있는 워커 풀에 맡긴다. 풀은 3분 쉬면 꺼지므로 읽을 것이 있을 때마다 여기서 띄운다: 재생은 `start()` 말고도 탭으로 돌아올 때(`release`) 이어진다. 막 띄운 풀이 일하기까지는 노트북에서 2초쯤 걸린다. 워커가 죽었으면 풀을 버리고 스레드로 이어 간다
- `on`은 사용자가 켰다는 뜻이고, `hold(이유)`/`release(이유)`는 잠깐 멈추는 것이다: 막대 끌기(`seek`), 그림 복사(`capture`), 다른 탭이나 라이브러리에 가려진 동안(`hideEvent`). 손으로 프레임을 넘기면 꺼진다. `PgUp`/`PgDn`은 재생을 이어 간다
- 막대는 `letterbox()` 아래쪽 가운데에 있고 정보 표시(`T`)를 따른다. 좁은 패널에서는 모서리 글자의 옆이나 위로 비킨다 (`bottom_text`). `P`로 옮길 때는 글자와 함께 제자리에 있는 것이 맞다 (영상 안에서 보는 곳이 바뀌는 것이다). 화면을 그림으로 만드는 코드는 그 앞뒤로 `capture(True)`/`capture(False)`를 부를 것 (막대가 그림에 들어가지 않게)
- `S`는 활성 패널, 동기화 그룹에 들었으면 그 그룹 전체

### 거리 (`scale_between`)
- 두 점마다 축척을 묻는다. `SequenceOfUltrasoundRegions`가 있으면 `PixelSpacing`은 보지 않는다. 두 점이 단위가 cm인 같은 2D 영역(RegionSpatialFormat 1) 안에 있어야 하고, 겹친 영역은 우선순위 비트로 고르며, 같은 우선순위끼리 축척이 다르면 모르는 것으로 한다
- 영역이 하나라도 영상 밖으로 나가면(끝 좌표가 행·열 수보다 크면) 모두 믿지 않는다: 보낼 때 줄이거나 자른 영상에 원래 크기의 좌표가 남은 것이다. pydicom의 공개 견본 `examples_ybr_color.dcm`(320×240에 640×480의 영역)이 그렇다. 줄였는데도 영역이 영상 안에 드는 파일은 알아볼 방법이 없다
- `(None, None)`이면 화면은 px다. **확실하지 않을 때 mm를 내주는 쪽으로 고치지 말 것**

## 사용자 데이터 경로 (`_app_data_dir`, line 168)
- `%APPDATA%\HwangViewer\settings.json` — 언어 설정 (옛 위치 `dicom_viewer.py` 옆 `settings.json`은 읽기만 함)
  - one-file EXE에서 `__file__` 옆은 종료 시 삭제되는 임시 폴더라 설정이 저장되지 않았음
- `viewer.log` — `[TIMER]` 로그 (`_log()`, 1 MB 넘으면 `viewer.log.1`로 교체). 창 모드 EXE는 콘솔이 없으므로 여기서 확인
- `crash_log.txt` — 처리 안 된 예외 + faulthandler (`_install_crash_logging`, line 245)
  - 커스텀 `sys.excepthook` 때문에 슬롯 안 예외로 PyQt6가 앱을 abort하지 않음 → 상태바에 안내
- `%LOCALAPPDATA%\HwangViewer\library.db` (+ `-wal`, `-shm`) — 스터디 색인 (`_local_data_dir`, line 179). **환자 이름·ID가 들어 있음**
  - `%APPDATA%`가 아닌 이유: 도메인 PC에서는 네트워크 공유로 리디렉션되는 경우가 많고, 네트워크 위의 SQLite는 손상 위험이 있음
- `%LOCALAPPDATA%\HwangViewer\thumbs\` — 라이브러리 시리즈 썸네일 PNG 캐시 (6000개 넘으면 오래된 것부터 정리). 이름이 `-c.png`로 끝나면 v4.8부터의 컬러 썸네일이고, 그 전의 회색 `.png`는 새로 만들 때까지 보여 주고 지운다
- `<프로그램 폴더>\HwangViewer-library.db` — 있으면 `library.db` 대신 이 파일을 색인으로 쓴다 (`_open_library`, `_program_dir`; 열지 못하면 사용자별 색인으로). 썸네일 캐시는 항상 `%LOCALAPPDATA%`. `.gitignore`에 있음 (환자 이름·ID)

## 아키텍처 핵심 사항
- PyQt6 기반 — QPixmap/QImage는 반드시 main thread에서 생성
- 썸네일 병렬화 시: numpy array까지만 thread에서 처리, QPixmap 변환은 main thread
- `multiprocessing.freeze_support()` — 파일 상단(PyQt6 import 전)에서 호출: EXE 워커가 Qt DLL을 로드하지 않음. `main()` 아래에도 남아 있음
- 워커에서 도는 함수(`_read_dicom_header(s)`, `_read_pixel_array`, `_thumbnail`, `read_index_record(s)`, `anonymize_files`, `erased_picture`, `frames_of_file`, `hve.copy_files`, `hv_nifti.convert_series`)는 top-level·Qt 없이 유지 (pickle + 워커에 Qt 없음). `hv_dicom.py`/`hv_library.py`/`hv_anonymize.py`/`hv_export.py`/`hv_nifti.py`에 두고 이 모듈들은 Qt를 import하지 않는다
- 명령줄 인자로 경로를 받으면 시작 시 로드 (탐색기에서 exe에 폴더 드롭, 보내기 메뉴)
- 헤더 캐시 `_header_cache`: 같은 폴더(또는 같은 스터디) 재로드 시 1단계 스킵
- 버전 문자열은 `APP_VERSION` 하나 (창 제목, 로딩 창, About, spec의 파일 버전 정보)

## 주요 클래스 위치

`dicom_viewer.py`

| 클래스 | Line | 역할 |
|--------|------|------|
| `LocaleManager` | 1041 | i18n 싱글톤 (한국어, 영어, 스페인어, 일본어, 중국어) |
| `GroupSyncManager` | 1257 | 멀티패널 슬라이스 동기화 관리 (탭마다 하나) |
| `AutoSizeLabel` | 1438 | 동적 폰트 크기 자동 조정 라벨 |
| `_ClipPlayer` | 1485 | 클립 재생 (패널마다 하나) |
| `_ClipBar` | 1573 | 클립 아래의 재생 단추와 위치 막대 |
| `DicomPanel` | 1680 | 단일 슬라이스 뷰어 (W/L, 줌, 팬, 어노테이션) |
| `BValueOverlay` | 3553 | DWI b-value 필터 오버레이 |
| `SyncBadge` | 3647 | 패널별 그룹 동기화 뱃지 (클릭으로 토글) |
| `ViewerGrid` | 3697 | 멀티패널 레이아웃 그리드 (탭마다 하나) |
| `_AreaSelector` | 4248 | ROI 영역 선택 위젯 (Ctrl+Alt+C) |
| `_LayoutPicker` | 4340 | 레이아웃 선택 다이얼로그 |
| `SeriesSidebar` | 4440 | 왼쪽 사이드바 (시리즈 목록 + 썸네일, 탭마다 하나) |
| `LoadingWindow` | 4608 | 4단계 진행 상황 표시 스플래시 화면 |
| `_StudyTabBar` | 4718 | 페이지 위 탭 줄 (라이브러리 + 열린 스터디), 가운데 클릭으로 닫기 |
| `_KeyMenu` | 4740 | 항목마다 글자 키 하나로도 고를 수 있는 팝업 메뉴 (`C` 닫기 선택) |
| `_ViewerSession` | 4767 | 뷰어 탭 하나: 자기 `SeriesSidebar` + `ViewerGrid` + `GroupSyncManager` + 시리즈 목록 |
| `DicomViewer` | 4827 | 메인 윈도우 (QMainWindow). 중앙은 탭 줄 + `QStackedWidget`(라이브러리 / 탭별 뷰어 페이지) |

`hv_library.py` / `hv_library_ui.py`

| 클래스 | 위치 | 역할 |
|--------|------|------|
| `Library` | hv_library.py:706 | SQLite 색인: 폴더 등록, 스캔, 스터디·시리즈 조회, 상태/메모/태그 |
| `_SyntheticIds` | hv_library.py:426 | UID 없는 파일의 스터디·시리즈 ID (폴더 내용 기반) |
| `LibraryScanner` | hv_library_ui.py:1781 | 백그라운드 스캔 스레드 (등록 폴더를 차례로 색인, Qt 시그널로 진행 보고) |
| `CollectionCopier` | hv_library_ui.py:1868 | 컬렉션으로 복사하고 검사를 내보내는 백그라운드 스레드 (작업을 차례로, 진행·중지) |
| `_FormDialog` | hv_library_ui.py:2534 | 폴더를 만드는 창의 공통 부분 (저장 위치, 고르는 단추, 글에 맞춘 높이) |
| `_ExportDialog` | hv_library_ui.py:2729 | 검사 내보내기 (형식, 시리즈 이름, 저장 위치·폴더 이름, 안 되는 이유) |
| `_SourceTree` | hv_library_ui.py:2197 | 왼쪽 트리: 스터디를 컬렉션 위에 드롭 |
| `_NewCollectionDialog` | hv_library_ui.py:2625 | 새 컬렉션 (이름, 저장 위치, 익명화 여부·번호 앞글자·날짜 처리, 클라우드 동기화 경고) |
| `_FieldsForm` | hv_library_ui.py:2293 | 연구·교육 컬렉션의 입력 칸 (오른쪽, 상세 아래) |
| `_LeftOutDialog` | hv_library_ui.py:2825 | 익명화 사본이나 내보내기에서 빠진 영상, 옮기지 않은 입력 칸의 목록 |
| `_StudyModel` / `_StudyProxy` | hv_library_ui.py:2017 / 2147 | 스터디 표 모델, 검색·기간·모달리티·보기 필터와 정렬 |
| `ReviewDialog` / `Item` / `_Canvas` | hv_review_ui.py:163 / 42 / 62 | 초음파 확인 창 / 확인하는 영상 하나 / 끌어서 지우는 그림 |
| `LibraryPage` | hv_library_ui.py:2876 | 라이브러리 화면 (소스 트리, 검색, 스터디 표, 시리즈 썸네일, 상세) |

## 주요 함수 위치

| 함수 | 위치 | 역할 |
|------|------|------|
| `_read_dicom_header()` / `_read_dicom_headers()` | hv_dicom.py:72 / 87 | 워커용 헤더 읽기 (단건 / 배치) |
| `_read_pixel_array()` | hv_dicom.py:331 | 영상이나 프레임 하나의 화소: float32 회색 또는 uint8 RGB (패널, prefetch, 썸네일 공용) |
| `_thumbnail()` | hv_dicom.py:390 | 썸네일용 bytes, 회색 또는 RGB (워커) |
| `images_of()` / `_frames_of()` / `image_starts()` / `image_key()` | hv_dicom.py:191 / 200 / 222 / 227 | 파일 하나를 넘겨 볼 항목들로 / 프레임별 헤더 / 영상이 시작하는 자리 / 영상 하나를 가리키는 키 |
| `_read_frame()` / `windowed()` | hv_dicom.py:287 / 379 | 프레임 하나만 읽기 / W/L을 적용한 화면 값 |
| `scale_between()` | hv_dicom.py:419 | 두 점 사이에서 통하는 mm/화소, 모르면 (None, None) |
| `_collect_dicom_candidates()` | hv_dicom.py:486 | 후보 파일 수집 |
| `_tag()` / `_fmt_date()` | hv_dicom.py:555 / 579 | 태그 값 → 표시용 문자열 (한글 인코딩 처리) |
| `_get_pool()` / `_ensure_pool_warm()` / `_trim_idle_pool()` | 83~ | 워커 풀 생성 / 미리 띄우기 / 유휴 종료 |
| `_discard_pool_if()` | 135 | 라이브러리 스캐너가 쓰던 풀이 깨졌을 때만 버림 |
| `_app_data_dir()` / `_local_data_dir()` | 168 / 179 | 설정·로그 폴더 / 색인·썸네일 폴더 |
| `_log()` / `_install_crash_logging()` | 223 / 245 | 로그, 크래시 로그 |
| `DicomPanel.load_series()` | 1753 | 패널에 시리즈 로드, 픽셀 캐시·W/L 초기화 |
| `DicomPanel._get_pixel()` | 1867 | 캐시 → prefetch 결과 → 디스크 순으로 픽셀 확보 |
| `DicomPanel._schedule_prefetch()` | 1976 | 주변 슬라이스 미리읽기 |
| `DicomPanel._read_ahead()` | 1958 | 미리읽기 하나를 스레드나 워커에 맡기기 |
| `DicomPanel._render()` | 2023 | 현재 슬라이스 QPixmap 렌더 |
| `ViewerGrid.load_multi_series()` | 3997 | 여러 패널에 시리즈 분배 |
| `DicomViewer._scan_headers()` | 5243 | 1단계 헤더 스캔 |
| `DicomViewer._make_thumbnails()` | 5279 | 3단계 144×144 썸네일 (병렬) |
| `DicomViewer._load_path()` / `_load_candidates()` / `_load_into_tab()` | 5741 / 5761 / 5780 | 경로 열기(0단계) / 재진입 방지 / 1~4단계 + 탭 선택 |
| `DicomViewer.toggle_library()` / `_show_library()` | 5914 / 5918 | 라이브러리 ↔ 현재 뷰어 탭 전환 (`W`) |
| `DicomViewer._new_session()` / `_tab_for_load()` / `_activate_session()` / `_close_session()` | 5946 / 6032 / 6066 / 6146 | 탭 만들기 / 로드가 들어갈 탭 고르기 / 현재 탭 바꾸기 / 탭 닫기 |
| `DicomViewer._ask_close_tabs()` | 6122 | `C`: 이 환자만 / 모든 환자 닫기 선택 팝업 |
| `DicomViewer._name_session()` / `_make_room_for_tab()` | 5999 / 6047 | 탭 제목·툴팁 / 탭 수 상한에서 오래된 탭 닫기 제안 |
| `DicomViewer._open_from_library()` / `start_library()` | 6228 / 6255 | 라이브러리에서 스터디 열기 / 시작 시 화면 선택 + 백그라운드 재스캔 |
| `DicomViewer._open_dropped()` | 6690 | 드롭: 폴더 여러 개면 탭 하나씩, 아니면 첫 항목 |
| `read_index_record()` | hv_library.py:231 | 워커용 색인 레코드 읽기 (필요한 태그만) |
| `_common_dir()` | hv_library.py:535 | 정렬상 첫·끝 경로로 스터디의 공통 폴더 계산 |
| `Library.add_root()` / `scan_root()` | hv_library.py:853 / 928 | 폴더 등록 (겹침 처리) / 증분 스캔 |
| `Library.studies()` / `study_files()` | hv_library.py:1078 / 1166 | 목록용 스터디 행 / 열 파일 목록 (SOP UID 중복 제거) |
| `Library.create_collection()` / `adopt_collection()` | hv_library.py:1358 / 1405 | 새 컬렉션 / 디스크에 있는 컬렉션 등록 |
| `Library.copy_plan()` / `register_copy()` | hv_library.py:1438 / 1786 | 복사할 파일과 자리 정하기 / 복사 전에 `collection.json`에 등록 |
| `Library.sync_collection()` | hv_library.py:1814 | `collection.json` ↔ 색인 맞추기 (3-way) |
| `Library.set_fields()` / `set_purpose()` / `unwritten_fields()` | hv_library.py:1222 / 1250 / 1241 | 입력 칸 저장 / 용도 바꾸기 / `collection.json`에 아직 못 쓴 검사 수 |
| `Library.trash_list()` / `forget_copy()` | hv_library.py:1907 / 1926 | 빼기: 휴지통으로 보낼 것 / 색인·`collection.json`에서 지우기 |
| `Library.create_anonymous()` / `start_anonymous()` / `undo_anonymous()` | hv_library.py:1383 / 1667 / 1709 | 익명화 컬렉션 만들기 / 스터디에 번호·날짜 이동·폴더 배정 / 끝까지 봤는데 넣을 것이 없을 때 되돌리기 |
| `Library.copy_into()` / `linking_table()` | hv_library.py:1496 / 1770 | 복사 실행 (컬렉션 종류에 맞게) / 연결표 행 |
| `Library.export_plan()` / `export_studies()` | hv_library.py:1530 / 1561 | 내보낼 파일 목록 / 내보내기 실행 (중지 파일, 워커 풀 유지) |
| `Library.filters()` / `save_filter()` / `_filters_moved()` | hv_library.py:1293 / 1314 / 1343 | 저장된 필터 읽기 / 저장 / 폴더가 옮겨졌을 때 경로 고치기 |
| `export()` / `copy_files()` / `write_directory()` | hv_export.py:94 / 291 / 386 | 내보내기 전체 / DICOM 워커 작업 하나 / DICOMDIR 쓰기 |
| `convert_series()` / `_arrange()` / `_step()` / `_volumes()` | hv_nifti.py:597 / 358 / 306 / 335 | NIfTI 워커 작업 하나 / 영상을 볼륨으로 나누기 / 간격 확인 / 같은 자리의 여러 영상 나누기 |
| `anonymize_files()` / `anonymize_studies()` | hv_anonymize.py:1094 / 1113 | 워커 작업 하나 / 복사 작업 전체 |
| `image_regions()` / `erased_frame()` / `_erase()` / `_is_black()` | hv_anonymize.py:345 / 404 / 478 / 514 | 초음파 영상의 영역 / 지운 화소(화면과 사본 공용) / 데이터셋의 화소 바꾸기 / 쓴 파일 확인 |
| `LibraryPage._review()` / `_add_reviewed()` | hv_library_ui.py:4537 / 4557 | 확인 창 띄우기 / 확인한 영상 복사 |
| `Library._carry_fields()` / `text_identifiers()` / `found_in_text()` | hv_library.py:1684 / hv_anonymize.py:495 / 565 | 적어 둔 내용을 익명화 사본으로 옮기기 / 글에서 찾을 이름·번호·날짜 / 글 검사 |
| `why_not()` / `anonymize()` / `_passes()` | hv_anonymize.py:365 / 939 / 978 | 빼야 할 영상인지 / 데이터셋 익명화 / 쓴 파일 다시 검사 |
| `LibraryPage.save_linking_table()` / `save_list()` / `_save_table()` | hv_library_ui.py:4823 / 4845 / 4793 | 연결표 / 검사 목록 저장 (`.xlsx` 또는 CSV) / 둘이 같이 쓰는 파일 쓰기 |
| `LibraryPage.hide_diagnoses()` / `_cover()` / `hides_diagnosis()` | hv_library_ui.py:3611 / 3625 / 3605 | 진단 가리기 켜고 끄기 / 고른 검사의 칸 가리기 / 뷰어가 묻는 것 |
| `ViewerGrid.hide_diagnosis()` | 4080 | 그 탭의 오버레이에서 검사명 빼기 |
| `LibraryPage.add_to_collection()` / `take_out()` / `delete_collection()` | hv_library_ui.py:4469 / 4919 / 4996 | 컬렉션에 복사 / 빼기 / 삭제 |
| `LibraryPage.export_studies_dialog()` / `_on_exported()` | hv_library_ui.py:4661 / 4714 | 내보내기 창 / 결과 알리기 |
| `LibraryPage._set_conditions()` / `_on_conditions()` / `save_filter()` / `_count()` | hv_library_ui.py:3844 / 3869 / 3924 / 3880 | 검색란과 단추 채우기 / 사용자가 조건을 바꿨을 때 / 필터 저장 / 필터가 찾는 검사 수 |
| `merge_fields()` | hv_collection.py:310 | 입력 칸의 3-way 병합 |
| `LibraryPage._arrange()` / `_show_fields()` / `_save_fields()` | hv_library_ui.py:3555 / 4113 / 4134 | 보는 컬렉션에 맞게 열·오른쪽 칸 배치 / 입력 칸 채우기 / 저장 |
| `DicomViewer._close_sources()` | 6184 | 휴지통으로 갈 사본을 열어 둔 탭 닫기 |
| `_dir_tree()` / `LibraryPage._attach_dirs()` | hv_library_ui.py:1641 / 3461 | 하위 폴더 트리 만들기 / 펼칠 때만 항목 생성 |
| `LibraryPage.reload()` / `open_selected()` / `add_folders()` | hv_library_ui.py:3350 / 4256 / 5027 | 목록 새로고침 / 선택 스터디 열기(여러 개면 탭 하나씩) / 폴더 등록 + 스캔 |

## 뷰어 탭 (여러 스터디 동시에 열기)

중앙 위젯 = 탭 줄(`_StudyTabBar`) + `QStackedWidget`. 탭은 `📚 라이브러리` 하나와 열린 스터디마다 하나.

- 탭 하나 = `_ViewerSession` 하나 = 자기 사이드바·그리드·동기화 관리자. 상태를 저장/복원하지 않고 **위젯을 그대로 둔 채 페이지만 바꾼다** → 레이아웃, W/L, 줌, 팬, 어노테이션, b-value 필터, 동기화 그룹이 탭마다 그대로 남는다
- `DicomViewer.viewer_grid` / `sidebar` / `sync_manager` / `_series_list` / `_series_page`는 **현재 탭(`self._session`)으로 가는 property**다. 기존 코드는 이름 그대로 쓰면 현재 탭에 작용한다. 다른 탭을 건드리려면 `session.grid` 등을 직접 쓴다
- 스터디가 없을 때는 닫을 수 없는 빈 탭("뷰어") 하나가 있다(`source is None`). 첫 로드는 새 탭을 만들지 않고 이 탭을 채운다. 마지막 탭을 닫으면 빈 탭이 다시 생기고, 등록된 폴더가 있으면 라이브러리로 돌아간다
- 같은 것을 다시 열면(`source` 일치 + 파일 수 일치) 새로 읽지 않고 그 탭으로 이동. 파일 수가 달라졌으면 같은 탭에 다시 로드
- 뒤로 간 탭은 `release_pixels()`로 픽셀 캐시를 비운다 (화면에 떠 있던 QPixmap은 유지). 헤더와 썸네일은 탭이 열려 있는 동안 메모리에 남으므로 `_MAX_STUDY_TABS = 10` 상한. 상한에서는 가장 오래 안 본 탭을 닫을지 묻는다
- 로딩 중(`self._loading`)에는 다른 로드, 다른 뷰어 탭으로 전환, 탭 닫기를 막는다. 로딩이 `processEvents()`를 돌리기 때문에, 그 사이 `self._session`이 바뀌면 영상이 다른 환자 탭에 들어간다. **로딩 경로에 새 코드를 넣을 때 `self._session`이 중간에 바뀌지 않는다는 이 전제를 깨지 말 것**
- 새 탭은 직전 탭의 오버레이 표시(T)와 Cross-reference 상태를 이어받는다. 레이아웃은 사용자가 직접 고른 경우(`layout_chosen`, `_change_layout`에서 설정)에만 이어받고, 아니면 시리즈 수로 자동 선택
- 탭 줄은 `NoFocus` — 방향키는 항상 활성 패널의 슬라이스 이동
- 단축키: `Ctrl+W` 탭 닫기, `Ctrl+Tab`/`Ctrl+PgDn` 다음, `Ctrl+Shift+Tab`/`Ctrl+PgUp` 이전. 탭 가운데 클릭 = 닫기, 우클릭 메뉴 = 닫기/다른 탭 닫기/모두 닫기
- `C` (`_ask_close_tabs`): 현재 탭 아래에 `_KeyMenu` 팝업 — 다시 `C`/`Enter` = 이 환자만 닫기, `A` = 모든 환자 닫기(`_close_all_sessions`), `Esc` = 취소. 닫힌 탭의 어노테이션은 사라지므로 탭이 하나여도 묻는다. 뷰어 전용 액션이라 라이브러리 화면에서는 꺼져 있고 글자는 검색으로 간다. `_KeyMenu`는 글자 키를 직접 처리한다(Qt 메뉴 니모닉은 macOS에서 꺼져 있음). 팝업은 `popup()`으로 띄우므로 테스트는 `QApplication.activePopupWidget()`에 키를 보낸다
- 메시지 상자의 확인/예/아니요/취소는 `_ButtonTexts`(QTranslator)가 `btn_*` 문자열로 바꾼다. 새 대화상자는 표준 버튼을 그대로 쓰면 된다
- 탭 문자열(`tab_*`, `status_tab_switched`, `status_loading_busy`)은 `dicom_viewer.py`의 `_TRANSLATIONS`에 5개 언어로 있음

## 스터디 라이브러리 (worklist)

`W` 키, 툴바 `📚 Library`, 또는 탭 줄의 `📚 라이브러리` 탭으로 같은 창 안에서 라이브러리 ↔ 뷰어를 오간다. 등록된 폴더가 있고 명령줄 경로가 없으면 라이브러리 화면으로 시작한다.

### 원칙
- **폴더** = 사용자의 DICOM 폴더를 제자리에서 색인만 한다. 절대 수정·이동·삭제하지 않는다. "목록에서 제거"도 색인만 지운다
- **컬렉션** = 항상 복사본. "복사할까 링크할까"를 묻지 않는다. 지우는 것은 컬렉션 안의 복사본뿐이고, 언제나 휴지통으로 보낸다 (휴지통이 없는 위치면 지우지 않고 알린다)
- 색인은 다시 만들 수 있는 캐시다. 손상되면 `library.db.damaged-<시각>`으로 옮기고 새로 만든다. 스키마 버전이 바뀌면 색인 테이블만 비우고 재스캔
- 사용자가 입력한 것(`study_user`: 상태, ★, 메모, 태그, 연 시각)은 StudyInstanceUID에 묶여 재스캔·색인 재생성·폴더 재등록 후에도 남는다
- 연결이 끊긴 드라이브의 스터디는 목록에 회색으로 남고 열기만 막힌다 (지우지 않음)
- 로그(`[LIBRARY] scan folder #<id>: …`)에는 개수와 시간만 쓴다. 환자 이름·ID·경로를 로그에 쓰지 않는다

### 색인 (`hv_library.py`)
- 테이블: `root`(등록 폴더), `file`(root_id + 상대경로, size, mtime_ns, SOP/Series UID — series_uid가 NULL이면 "DICOM 아님"으로 기억), `series`, `study`, `study_root`(스터디가 어느 폴더에 몇 장, 그 안의 어느 하위 폴더 `subdir`), `study_user`, `study_fields`(연구·교육 컬렉션의 입력 칸), `meta`
- `SCHEMA_VERSION = 2` (2에서 `study_root.subdir` 추가). 1 → 2는 `_upgrade_from_1`이 파일을 다시 읽지 않고 기존 `file` 행에서 계산한다. 그 밖의 버전 불일치는 색인 테이블을 비우고 재스캔
- `subdir` = 그 폴더 안에서 스터디 파일 전체의 공통 폴더('/' 구분, '' = 등록 폴더 자체). `_summarise_root`가 스터디별 `MIN(relpath)`/`MAX(relpath)`만으로 계산한다(정렬상 첫·끝 문자열의 공통 접두사 = 전체의 공통 접두사). 시리즈가 하나뿐인 스터디는 그 시리즈 폴더가 `subdir`이 되고, 파일이 여러 가지에 흩어진 스터디는 공통 조상이 된다
- 검사 하나의 파일을 찾는 질의는 `_FILES_OF_STUDY`를 쓴다. `CROSS JOIN`은 SQLite가 `series`부터 찾게 하려는 것이다: 맡겨 두면 그 폴더의 파일을 모두 훑는다 (50만 장에서 검사마다 0.1초. 시험이 질의 계획을 확인한다)
- SQLite WAL + `synchronous=NORMAL`, 스레드마다 연결 하나 (`threading.local`), 쓰기 트랜잭션은 짧게
- 증분 스캔: `os.scandir`로 (크기, mtime)만 비교해 바뀐 파일만 읽음. 폴더별로 `.dcm`이 있으면 `.dcm`만. 400개마다 커밋, 2000개마다 화면 갱신
- 읽기는 뷰어와 같은 워커 풀을 32개 묶음으로, 동시에 워커 수만큼만 제출 (폴더 열기가 굶지 않게). 풀이 깨지면 스캔 스레드에서 직접 읽음
- UID가 없는 파일은 폴더 단위로 ID를 합성한다 (`_SyntheticIds`: `x2-study-…`/`x2-series-…` = 파일 수·크기 + 첫·가운데·끝 파일 내용 + 환자 ID의 해시). 경로와 무관하므로 폴더를 옮겨도 상태·메모가 남는다
  - 첫 파일만 쓰지 않는 이유: 익명화된 데이터는 첫 슬라이스가 빈 영상이라 증례끼리 같은 경우가 있다
  - 이미 색인된 폴더에 파일이 늘면 기존 행의 ID를 이어 쓴다. 같은 등록 폴더 안에 내용이 같은 폴더가 또 있으면 경로를 섞어 다른 스터디로 둔다
  - v4.3까지의 ID(`x-…`, 절대 경로의 해시)는 다음 스캔에서 한 번 다시 읽고 `study_user`를 새 ID로 옮긴다 (`_move_user_entry`)
- 폴더 겹침: 같은 폴더(`exists`), 이미 등록된 폴더의 하위(`inside`), 상위 폴더 등록 시 하위 폴더 흡수(`merged`, 다시 읽지 않음)

### 이동: 내보내기 / 가져오기
- `root.rel` = 등록 폴더의 경로를 색인 파일이 있는 폴더 기준 상대 경로로도 저장 ('/' 구분, 다른 드라이브면 `''`, 기록 전이면 NULL → 열 때 채움). `ALTER TABLE`로 추가하므로 스키마 버전은 그대로
- 색인을 열 때 `_follow_moved_roots()`: 저장된 절대 경로와 `색인 폴더 + rel`이 다를 때만 디스크를 확인해 폴더를 새 위치로 돌린다 (USB 드라이브 문자 변경, 폴더째 복사). 판단은 `_moved_with()`
  - 새 위치는 **색인이 아는 파일이 거기 있을 때만** 믿는다 (`_holds`: 그 폴더의 파일 8개 중 과반이 같은 크기로 존재). 이름만 같은 폴더, 그리고 항상 존재하는 `.`/`..`을 잘못 잡지 않기 위함
  - 색인 폴더 **옆/위**(`.`, `../…`)에 있던 폴더는 옛 경로가 남아 있으면 그대로 둔다
  - 한 번도 스캔하지 않은 폴더는 색인 폴더 **아래**에 있을 때만 이름으로 따라간다
  - 다른 등록 폴더와 겹치게 되면 옮기지 않는다 (`_overlaps`)
  - 옮기지 않았으면 rel을 고치지 않는다 → 원래 PC에서 USB 사본을 한 번 열어 봐도 힌트가 남고, 다음에 다시 시도
- `Library(path, set_aside=False)`: 프로그램 옆 파일을 열 때 사용. 색인이 아닌 파일이어도 옮기거나 새로 만들지 않고 예외 → 사용자별 색인으로 열고 상태바에 알림. `OperationalError`(잠김·읽기 전용)는 어느 경우에도 "손상"으로 치지 않는다
- `Library.export_to(dest)`: SQLite backup으로 단일 파일 사본(`journal_mode=DELETE`), rel은 사본 위치 기준으로 다시 계산. DICOM은 복사하지 않는다
- `Library.import_from(src)`: 다른 색인 파일을 (`-wal`까지 임시 폴더에 복사한 사본으로 읽어, 원본은 건드리지 않고) 지금 색인에 합친다 — 폴더(겹침 규칙은 `add_root` 그대로), 원본의 스키마 버전이 `_IMPORTABLE_VERSIONS`(1, 2 — `file`/`series`/`study` 표 구조가 지금과 같은 버전)에 들면 그 폴더의 색인 행(바로 목록에 보임, 이어지는 스캔은 바뀐 파일만. `study_root`는 원본에서 읽지 않고 여기서 다시 계산하므로 `subdir`이 없는 버전 1 파일도 된다), `study_user`(더 진행된 상태, ★는 OR, 태그는 합집합, 메모는 이쪽 것이 비었을 때만)
- 화면: `⋯ → 라이브러리 내보내기… / 가져오기…` (`LibraryPage.export_library` / `import_library`). 내보내기 기본 폴더는 프로그램 폴더, 파일 이름은 `PORTABLE_NAME`
- 프로그램 폴더로 내보내면 그 자리에서 그 파일로 갈아탄다 (`LibraryPage.use_library`). 다음 실행부터 그 파일이 열리므로, 갈아타지 않으면 그 사이에 입력한 메모가 옛 색인에만 남는다
- `build.bat`은 `dist`를 지우고 다시 만든다 → `dist`에 내보낸 라이브러리 파일도 지워진다

### 컬렉션 (`hv_collection.py`, `Library`의 collections 부분)
- 디스크: `<위치>\<이름>\collection.json` + `환자_검사일_UID해시8\시리즈번호_설명_해시8\SOP해시20.dcm`. 이름은 `safe_name`이 Windows에서 쓸 수 있게 줄인다 (전체 경로 260자 안). 익명화하지 않으므로 폴더 이름에도 환자 이름이 있다
- DB: `root` 행 (`kind='collection'`, `ctype='general'`; 익명화 사본은 아래). 보기 키는 폴더와 같은 `('root', id)`이고, 열기·스캔·검색은 폴더와 같은 경로를 탄다. 스키마 버전은 2 그대로
- 등록 폴더 **안에** 컬렉션이 있어도 된다: 그 폴더의 스캔은 컬렉션 폴더를 건너뛴다 (`leave_out`). 컬렉션을 품는 상위 폴더를 등록해도 흡수하지 않는다 (`_overlaps(path, kind, others)`)
- 복사 (`copy_studies`, `CollectionCopier` 스레드): 임시 이름(`.hv-copy-<RUN><pid>-<순번>.part`)으로 쓰고 다 쓴 뒤 이름을 바꾼다 → 제 이름을 가진 파일은 항상 온전하다. 파일 이름이 SOP UID에서 나오므로 중복은 디스크에서 이름과 색인의 SOP UID로 거른다. 원본 읽기 오류는 그 파일만 실패로 세고, 컬렉션 쪽 쓰기 오류는 복사를 멈춘다. 여유 공간 200 MB를 남긴다. 끝나면 그 컬렉션만 스캔
  - Windows에서는 다른 프로그램(백신, 백업, 동기화)이 방금 쓴 파일을 열고 있으면 이름 바꾸기가 거부된다. `when_free`가 약 1.5초까지 다시 시도한다. 그래도 안 되면 복사를 멈추고, 남은 `.part`는 `drop_parts`가 지운다. `RUN`은 이번 실행의 표시로, 워커에는 `job['run']`으로 넘긴다 (워커가 import한 모듈의 `RUN`은 다른 값). 그때까지도 잡혀 있어 못 지운 것은 `meta`의 `parts:<id>`에 적어 두었다가 다음 스캔에서 지운다(프로그램을 껐다 켠 뒤에도). 그 밖의 `.part`는 다른 PC가 복사 중일 수 있어 하루가 지난 것만 지운다. 컬렉션이 아닌 등록 폴더에서는 아무것도 지우지 않는다
  - 오류 문구에 `strerror`만 쓴다. 예외 문자열에는 경로(환자 이름)가 들어 있다
  - 스터디 폴더 만들기 → `register_copy` → 파일 순서를 지킬 것. 폴더 없는 항목은 `sync_collection`이 지운다. UID 없는 스터디의 ID는 `collection.json`의 `series` 표에만 있다
- `collection.json` 동기화 (`sync_collection`): 스캔이 끝날 때, 입력 1.2초 뒤, 종료할 때. `meta`의 `manifest:<id>`(마지막으로 맞춘 파일의 sha1)와 `entries:<id>`(그때의 내용)를 기준으로 어느 쪽이 바뀌었는지 판단한다 (`merge_user`: 바뀐 쪽을 따르고, 둘 다 바뀌었으면 메모는 둘 다, 태그는 합치되 어느 쪽이든 지운 것은 뺀다). 파일은 내용이 달라질 때만 쓴다
  - 사용자 입력 칸이 없는 항목(`has_user_part`가 False)은 "비웠다"가 아니라 "모른다"이다
  - 모르는 키는 그대로 둔다 (더 새로운 버전). 읽을 수 없는 파일은 `collection.json.damaged-<시각>`으로 옮기고 새로 쓴다
  - `dir`은 폴더 이름 하나만 인정한다 (`entry_dir`). 사람이 고칠 수 있는 파일이라 `..`나 절대 경로를 믿지 않는다
- 빼기 (`trash_list`): 스터디 폴더에 색인이 아는 그 스터디 파일만 있으면 폴더째, 아니면 파일만. 빼기와 삭제는 모두 `LibraryPage._discard`를 거친다
  - 보내기 전에 `copies_leaving(키 목록, 읽는 중인 future 목록)` 시그널로 그 사본을 연 뷰어 탭을 닫는다 (`_close_sources`; 열어 두면 스크롤이 멈춘다)
  - Windows는 열린 파일이 있는 폴더를 옮기지 않는다. 이미 시작된 읽기는 취소할 수 없으므로 끝나기를 기다린다(최대 `_READ_WAIT` 4.5초): 라이브러리 썸네일(`_thumb_jobs`)과 뷰어의 미리읽기(`_prefetch_reads`, 닫힌 탭의 것 포함). **사본을 읽는 백그라운드 작업을 새로 만들면 이 목록에 넣을 것**
  - 백신처럼 우리가 모르는 쪽이 잡고 있으면 `_BIN_WAITS`(합계 1.2초)만큼 다시 시도한다. 이 시간은 스터디마다가 아니라 작업 전체가 나눠 쓴다 — 휴지통이 없는 위치에서는 모든 스터디가 거부되기 때문
- 이름 바꾸기는 표시 이름만 바꾼다. 폴더 이름을 바꾸면 열려 있는 탭과 다른 PC의 등록이 깨진다
- 기본 위치는 `문서\HwangViewer Library`, 문서가 동기화 폴더(`synced_folder`)면 사용자 폴더 아래. 마지막에 쓴 위치는 `meta`의 `collection_home`
- `+ 폴더 추가…`나 드롭으로 컬렉션 폴더(또는 컬렉션들이 든 폴더)를 고르면 컬렉션으로 등록한다 (`collections_in`)

### 용도와 입력 칸 (`hv_collection.FIELDS`, `study_fields`)
- 컬렉션의 용도: `general` / `research` / `teaching`. 익명화 여부와는 별개다 (`ctype`이 아니라 `root.purpose`와 `collection.json`의 `purpose`). NULL이거나 파일에 없으면 v4.5까지 만든 컬렉션이고 일반으로 본다. 언제든 바꿀 수 있고(컬렉션 우클릭 → 용도), 다른 용도의 입력 내용은 지우지 않고 숨기기만 한다
- 연구: 대상자 번호, 군, 시점, 포함 여부, 제외 사유. 교육(RSNA MIRC 구조): 제목, 병력, 소견, 진단, 감별진단, 토의, 난이도, 분과. 키워드 칸은 따로 두지 않았다 — 태그가 같은 일을 한다
- 칸을 늘리려면 `FIELDS`에 넣고 `lib_f_<이름>`(있으면 `lib_fp_` 예시, 선택지는 `lib_v_`)을 5개 언어로 추가한다. 목록 열로 보이려면 `_FIELD_COLS`, 여러 검사에 한꺼번에 넣을 수 있으려면 `_FIELDS_FOR_MANY`. 이름은 용도끼리도 겹치면 안 된다 (`FIELD_KINDS`가 하나로 합친다)
- 값은 **컬렉션마다** 따로다 (`study_fields`: root_id + study_uid → JSON). 메모·태그(`study_user`)는 검사에 붙지만, 같은 검사가 한 연구에서는 대조군이고 다른 곳에서는 교육 증례일 수 있기 때문. 선택지는 화면 언어와 무관한 영어 단어로 저장한다
- `collection.json`에는 검사 항목의 `fields`. 맞추는 방식은 메모와 같다 (`merge_fields`; 기준은 `entries:<id>`의 `fields`). `fields`가 없는 항목은 "비웠다"가 아니라 "모른다"이고, 글자가 아닌 값은 읽지 않되 그대로 둔다. v4.5.0도 모르는 키를 보존하므로 섞어 써도 된다
- `remove_root`는 그 컬렉션의 값을 지운다 (root id는 다시 쓰인다). `collection.json`에 남아 있으므로 다시 추가하면 돌아오지만, 드라이브가 빠져 아직 못 쓴 것은 사라진다 → 컬렉션 삭제 창에서 미리 알린다 (`unwritten_fields`). 검사를 뺐다가 다시 넣으면 값이 돌아온다
- 화면: 연구·교육 컬렉션을 볼 때만 상세 칸이 오른쪽으로 옮겨 가고 그 아래에 입력 칸(`_FieldsForm`), 목록에는 해당 열이 나온다 (`_arrange`). 배치를 바꿀 때 창이 커지지 않게 할 것 (시험이 있다): 페이지의 최소 폭은 무엇을 보든 같고(`_least_widths`), 창이 좁으면 왼쪽 트리(270 → 170)와 오른쪽 칸(400 → 필요한 만큼)이 줄어든다(`_fit_columns`). 글자는 0.7초 뒤와 검사를 떠날 때, 선택지는 바로 저장. 저장할 곳은 `_fields_of`(지금 보기가 아니라 칸을 채웠을 때의 컬렉션과 검사)이다
  - 여러 검사를 고르면 `_FIELDS_FOR_MANY`만 쓸 수 있고, 건드린 칸만 모두에 저장된다
  - 전에 쓴 값은 칸 안의 ▾로 고른다. `QCompleter`처럼 입력 중에 뜨는 팝업은 쓰지 않는다 (한글 조합과 부딪힐 수 있다)
- 익명화 컬렉션에서도 입력한 내용은 폴더와 함께 전달된다. 화면에 그 안내가 있다
- 익명화 사본으로 옮기기 (`copy_plan(…, fields_from)` → `_carry_fields`): 보고 있는 컬렉션(또는 '익명화 사본 만들기…'를 누른 컬렉션)에 적은 내용을 **사본의 용도에 해당하는 칸만** 옮긴다. 대상자 번호, 태그, 메모는 옮기지 않는다. `전체` 같은 보기에서 넣으면 어느 컬렉션의 내용인지 알 수 없으므로 옮기지 않고, 보통 컬렉션끼리의 복사에서도 옮기지 않는다
  - 글자 칸은 `hva.found_in_text`로 검사한다: 원본 헤더(시리즈마다 한 파일)의 이름·번호·날짜·병원(줄여 쓴 것 포함: `길동 님`, `가나다대`, `X-990017`의 `990017`), 그리고 연도가 있는 날짜, `N월 N일`, `March 15`, 7자리 이상 숫자, 전화·병리번호, 90세 초과 나이. 검사 수치(`_UNIT`이 뒤따르거나 `_NO_ID`의 말 뒤)와 논문·임상시험 번호는 걸리지 않게 한다. 이름의 일부는 흔한 말과 겹친다(지연, 정상, MIN, YOUNG): 한글 이름은 전체이거나 님·씨가 붙었을 때만, 로마자는 `_WORDS`에 든 말이면 다른 부분과 함께일 때만 걸린다(`_names_in_texts`). 패턴을 고칠 때는 `test_anonymize.Texts`의 두 목록(걸려야 할 것, 걸리면 안 될 것)에 예문을 넣을 것. 하나라도 걸리면 **칸 전체**를 두고 `held_back`으로 알린다(`_LeftOutDialog`의 둘째 표). 원본 헤더를 읽지 못하면 글자 칸은 모두 두고 온다. 연도만 있는 것과 선택지는 옮긴다
  - 알아보지 못하는 것: 별명, 직업, 성을 뺀 이름만 쓴 것(`길동이`), 사는 곳, 다른 사람이나 다른 병원의 이름, 그 환자의 날짜가 아닌 `3/15`(림프절 `3/15`와 구분할 수 없음), 영상 정보와 다른 글자로 적은 이름(DICOM에는 로마자, 글에는 한글). 화면에서 직접 읽어 보라고 안내한다
  - 스터디마다 한 번만. 사본에 `study_fields` 행이나 `collection.json`의 `fields`가 있으면(빈 `{}` 포함) 건드리지 않는다 — 사본에서 지운 내용이 되살아나면 안 된다

### 진단 가리기 (교육 컬렉션)
- 입력 칸 머리의 `진단 가리기`. 교육 컬렉션 전체에 걸리는 스위치 하나이고 `meta`의 `hide_diagnoses`에 남는다 (다시 켜도 가려진 채로 시작한다). 지금 가리고 있는 컬렉션 id는 `LibraryPage._hiding`이고 `reload`에서만 정한다
- 가리는 것: `_ANSWERS`(제목, 소견, 진단, 감별진단, 토의), 검사명, 태그, 메모. 목록의 열, 상세, 입력 칸, 검색(`_visible_text`)에서 모두 빠진다. 병력, 난이도, 분과는 보인다. **그 검사에 대해 새로 보여 주는 것을 만들면 답이 새지 않는지 볼 것** (`test_hiding_diagnoses`의 `visible_text`는 화면의 모든 글자를 읽는다)
- 칸은 비우지 않고 **감추기만** 한다. 비우면 저장 타이머가 빈 내용을 저장한다. 쓰고 있던 칸이 감춰지면 초점을 목록으로 옮긴다(`_cover`). Qt에 맡기면 다음 칸(분과)으로 가서, 목록을 움직이려는 ↓가 분과를 바꾼다
- `답 보기`는 고른 검사 하나에만, 다른 검사를 고를 때까지다 (`_answer_shown`)
- 뷰어: 그 컬렉션에서 연 탭(`study:<uid>@<root_id>`)은 오버레이에서 검사명과 프로토콜명, 탭 툴팁에서 검사명이 빠진다. `hiding_changed` 시그널이 오면 열린 탭 모두 `hides_diagnosis(source)`로 다시 묻는다
- 가리지 않는 것: 컬렉션 이름, 시리즈 이름, `전체 스터디` 같은 다른 보기

### 검사 목록 저장
- 컬렉션 우클릭 → `검사 목록 저장…` (`list_dialog` → `save_list`). 지금 걸린 필터와 상관없이 컬렉션 전체, 검사마다 한 줄. 용도에 맞는 입력 칸이 열로 들어간다. 제외 사유는 제외일 때만
- 익명화 컬렉션의 목록에는 ID, Accession No., 대상자 번호 열이 없다. 이름이 든 파일(보통 컬렉션의 목록, 연결표)은 익명화 컬렉션 폴더 안에 저장하지 못하게 하고, 동기화 폴더면 묻는다
- CSV에서 `=`, `+`, `-`, `@`로 시작하는 글은 앞에 `'`를 붙인다 (`csv_cell`; Excel이 수식으로 실행한다. `collection.json`은 다른 PC에서 올 수 있다). `.xlsx`는 그대로 쓴다

### 익명화 사본 (`hv_anonymize.py`, `Library`의 de-identified copies 부분)
- 컬렉션의 한 종류. `root.kind='anonymized'`, `ctype`과 `collection.json`의 `type`은 `anonymized:<set id>`, `format`은 `hwangviewer-anonymized-collection`. kind와 format을 보통 컬렉션과 다르게 둔 것은 **v4.4.0이 원본을 복사해 넣지 못하게** 하기 위함이다 (그 버전은 폴더로 보고 읽기만 한다). 그래서 "컬렉션인가"는 `kind != 'folder'`로 묻는다
- **원본을 그대로 복사해 넣는 길이 있으면 안 된다.** `copy_plan`/`copy_into`가 `_anon_key`로 갈라지고, 키(연결표)가 없는 라이브러리에서는 `NoLinkingKey`로 거부한다
- 연결표: `anon_set`(set_id, 앞글자, 날짜 처리, 비밀값)과 `anon_study`(set마다 원본 스터디 → 번호, 옮긴 일수, 새 UID, 환자 정보). **`library.db`에만 있고** 재스캔·색인 재생성으로 되살릴 수 없으므로 `_INDEX_TABLES`에 넣지 말 것. 목록에서 빼거나 컬렉션을 지워도 남고, `wipe`에서만 지운다. 내보내기는 DB 전체라 따라가고, 가져오기는 `_merge_linking`
- 번호: `앞글자-001`부터. 이 라이브러리의 번호와 그 컬렉션 색인에 있는 번호 중 가장 큰 것 다음 (다른 PC가 넣은 것과 겹치지 않게). 같은 환자인지는 `_same_patient` — 애매하면 다른 사람으로 본다 (두 사람을 한 번호로 합치는 쪽이 더 나쁘다)
- 번호를 되돌리는 것(`undo_anonymous`)은 그 스터디의 파일을 **모두 살펴봤고** 넣을 것이 없었을 때뿐이다. 중지나 오류로 끝난 스터디는 번호를 그대로 가진다. 번호가 다음 환자에게 가면 두 사람이 한 번호가 된다
- UID: `2.25.` + HMAC-SHA256(set의 비밀값, 원본 UID) 앞 128비트. 정해진 값이라 다시 넣어도 파일 이름이 같아 중복이 걸러지고, 비밀값 없이는 되짚을 수 없다
- 규칙: PS3.15 2026e 표 E.1-1을 `_ACTIONS`에 태그 목록으로 넣어 둠 (pydicom 사전에 없는 태그도 포함). `X/Z/D`처럼 고르는 항목은 보통 영상이면 첫째, 기능 그룹이 있는 다중 프레임이면 마지막. 표에 없는 것: 이름·날짜·LT/ST/UT/UR과 사전에 없는 태그는 지움, `_ALSO_REMOVED`, UI는 바꿈(클래스·코드 체계 UID 제외). 표를 새 판으로 바꿀 때는 `PROFILE`과 시험의 개수(653)도 고칠 것
- 남은 정보 검사: 원본에서 모은 이름 조각·번호·날짜(`_identifiers`)를 남은 글자 항목에서 찾아 그 항목을 지우고(`_drop_leaks`), 쓴 파일을 다시 읽어 한 번 더 본다(`_passes`). 통과 못 하면 파일을 남기지 않고 실패로 센다. 우리가 써 넣는 문구는 검사에서 빼야 한다(`_NOT_SEARCHED`; 환자 이름이 `PATIENT`인 자료가 전부 실패한 적이 있다)
- 빼는 영상(`why_not`): 화소 없음, `BurnedInAnnotation=YES`, 캡처(SOP Class, ConversionType, ImageType, 설명), `_PLAIN_MODALITIES`에 없는 종류, 컬러, 화소 안 오버레이. 초음파(`is_ultrasound`)는 이 규칙보다 먼저 갈라진다(아래). 이유 코드는 `SKIPPED`, 화면 문구는 `lib_an_r_<코드>`. 태그가 **있는지가 아니라 값이 있는지**(`_filled`)로 판단한다: Philips MR은 모든 영상에 빈 `ConversionType`을 넣어 두므로, 있는지만 보았을 때는 전부 캡처로 빠졌다
- 실행: `anonymize_files`를 8개씩 워커 풀에 (`_read_in_batches`의 `work`). 워커가 시작한 묶음은 취소되지 않으므로 `settle=True`로 부른다: 중지, 오류, 풀 고장, 예외 어느 경우에도 실행 중인 묶음을 기다려 그 결과까지 센 다음 끝난다 (**복사가 끝났다고 알린 뒤에 파일이 써지면 안 된다**). 컬렉션 쪽 쓰기 오류는 예외가 아니라 `(errno, 문구)`로 돌려준다 — 예외로 올리면 풀이 깨진 것으로 처리된다
- 색인과 파일의 Study/SOP UID가 다르면 실패로 센다 (색인한 뒤 다른 환자 파일로 바뀐 경우)
- 익명화된 스터디는 색인에서 별개의 스터디다. `미확인` 보기에서는 뺀다 (`row['anonymous']`). 마지막 사본 경고는 원본 UID로 찾는다 (`originals`)

### 초음파 익명화 사본 (v4.8.1; `hv_anonymize.py`의 Pictures of an ultrasound screen, `hv_review_ui.py`)
- 초음파 영상은 이름이 찍힌 화면 그림이다. `image_regions`(파일의 `SequenceOfUltrasoundRegions`)가 준 사각형 밖을 검게 지우고, **사람이 결과를 본 영상만** 넣는다. **보지 않은 초음파가 들어가는 길을 만들지 말 것**
- 복사는 두 번 돈다. 첫 번째: `why_not`이 `REVIEW`를 주면 워커는 쓰지 않고 `_about_review`(지울 영역, 파일의 크기와 수정 시각, 프레임 수)를 돌려주고, 이것이 `res['review']`에 모인다. CT·MR은 이때 들어간다. `LibraryPage._review`가 창을 띄우고, `_add_reviewed`가 확인한 것만으로 계획(`copy_plan`)을 **새로 만들어** 두 번째 복사를 한다. 확인하는 사이에 번호가 다른 환자에게 갔을 수 있기 때문이다. 두 번의 결과는 합쳐서 끝에 한 번만 알린다 (`enqueue(…, before)`, `_together`). 첫 번째가 중지나 오류로 끝났으면 창을 띄우지 않는다. 마지막 묶음 도중의 중지도 중지다: 확인할 것이 남아 있으면 `cancelled`로 끝낸다. 확인하는 사이에 원본이 옮겨지고 그 폴더를 다시 읽었으면 새 계획에 그 영상이 없다. 확인했는데 계획에 없는 것은 실패로 센다
- **화면에 보이는 것과 쓰는 것은 같은 함수(`erased_frame`)와 같은 사각형에서 나온다.** 한쪽만 고치지 말 것. 두 번째 복사 때 파일이나 영역이 확인했을 때와 다르면 실패로 센다. 쓴 파일은 다시 풀어 밖이 검은지 본다(`_is_black`; 클립은 세 프레임). 둘 다 헤더의 rescale을 적용하지 않은 값(`_stored`)을 본다: 적용하면 검은 0이 0이 아닐 수 있다
- 확인 창의 밝기: 저장된 값 그대로 보인다. 다만 회색 영상에서 파일의 W/L이 더 밝게 보이라고 하면 그만큼 밝힌다(`_white`, `erased_picture`). 값이 0~15뿐인 영상이 검게 나와 글자를 놓치는 일을 막으려는 것이다. W/L을 그대로 적용하지 않는 것은 잘려 나간 밝기에 글자가 숨을 수 있기 때문이다. 쓰는 화소는 바뀌지 않는다
- 영역이 없거나, 하나라도 영상 밖으로 나가거나, 그래픽(5)뿐이면 `regions`로 뺀다. 영역이 화면 거의 전부(97%)면 지운 것이 없으므로 창에 주의 문구가 나온다(`_hardly_erased`)
- 압축은 openjpeg의 `encode_buffer`로 JPEG 2000 무손실. pydicom의 인코더를 거치지 않는 것은 spec에 숨은 import를 늘리지 않으려는 것이다. 색은 RGB로 풀어 `YBR_RCT`로 쓴다. 원본이 손실 압축이었으면 `LossyImageCompression`을 `01`로 남긴다
- 두 번째 복사는 파일 하나씩, 워커의 절반으로 한다(`run`의 `long`). 클립 하나에 수십 초가 걸리므로 중지는 파일로 알리고 그동안 풀이 꺼지지 않게 한다: `_watched` (내보내기와 같이 쓴다)
- 확인 창: `Item.seen`은 그림이 실제로 화면에 나왔을 때만 켜진다(클립은 첫 프레임). 그림은 워커가 만들고 워커가 없거나 죽으면 스레드가 만든다. 워커에 맡기는 함수는 `hv_anonymize`에 둘 것 (`hv_review_ui`에 두면 워커가 Qt를 불러온다). 닫을 때 아직 읽는 중인 것은 `reading()`으로 `_thumb_jobs`에 넘긴다. 키는 목록이 아니라 `QShortcut`이 받는다. Enter로는 넣지 않는다. 재생 타이머는 `PreciseTimer`여야 한다 (기본 타이머는 Windows에서 초당 30장이 21장이 된다)

### 저장된 필터
- `meta`의 `filters`(JSON 목록): 이름, 보기, 검색어, 기간(일 수), 종류. 보기가 폴더면 **경로**로 저장한다 (root id는 다시 쓰인다). 그 폴더가 등록돼 있지 않으면 `view`가 None이고 화면에 나오지 않지만 지우지는 않는다. 색인 위치 이동(`_follow_moved_roots`)과 가져오기(`_merge_filters`)는 `_filters_moved`로 경로를 고친다
- 화면: 필터를 누르면 보기를 바꾸고 검색란·기간·종류 단추를 **그 조건으로 채운다** (`_set_conditions`). 따로 숨은 조건은 없다. 지금 쓰는 필터 이름은 `_applied` 하나이고, 사용자가 조건을 바꾸면 비운다(`_on_conditions`; 조건은 남는다). 필터를 쓰는 중에 다른 보기를 고르면 조건도 비운다
- 트리의 보기 키는 `('saved', 이름)`이지만 `_view`에는 절대 들어가지 않는다 (그 필터의 보기가 들어간다)
- `_on_source_changed`는 트리의 `currentItemChanged` 안에서 불린다. 여기서 트리를 다시 만들면 안 된다
- 책갈피 단추(`save_act`)는 저장할 조건이 있고 같은 필터가 없을 때만 보인다. 보일 때 최소 폭이 늘지 않도록 검색란의 최소 폭을 고정했다
- 개수(`_count`)는 진단을 가린 컬렉션이면 보이는 글자만으로 센다. 아니면 개수로 답이 샌다
- 종류 단추는 많은 것부터 7개인데, 지금 조건에 든 종류는 드물어도 자리를 준다 (`_rebuild_mod_chips`)

### 검사 내보내기 (`hv_export.py`, `hv_nifti.py`)
- 흐름: `_export_plans`(화면) → `Library.export_plan`(검사 하나의 파일 목록) → `_ExportDialog` → `CollectionCopier.export` → `Library.export_studies` → `hv_export.export`. 컬렉션 복사와 같은 스레드·같은 줄에서 차례로 돈다. 읽는 동안 그 컬렉션은 `busy_with`라서 빼기·삭제가 막힌다
- **우리가 만들지 않은 것은 지우지 않는다**: 시작할 때 `in_the_way`를 다시 확인하고(`error='taken'`), 다 못 만들었을 때 지우는 것은 `os.mkdir`로 우리가 만든 `DICOM` 폴더뿐이다. 이 순서를 바꾸지 말 것
- 컬렉션 폴더 안으로는 내보내지 않는다 (그 컬렉션의 검사로 색인된다)
- DICOMDIR (`_export_dicom`): 파일은 그대로 복사한다(`hvc.copy_file`). Implicit VR이거나 파일 헤더가 없으면 Explicit VR LE로 다시 쓰고 읽어서 확인한다(`_reencode`). 색인의 SOP UID와 다르면 실패(그 사이 다른 환자 파일로 바뀐 경우). UID가 없는 파일(`nouid`)과 제조사 전용 SOP Class(`private`)는 뺀다. 목록은 pydicom의 `FileSet`을 쓰지 않고 `write_directory`가 직접 쓴다: 파일을 다시 열지 않고 워커가 돌려준 항목만으로 만든다. 비어 있으면 안 되는 값(환자 ID, Study ID, 번호)은 목록에만 채우고 파일은 고치지 않는다
- 일부만 된 DICOM 폴더는 지운다. 받는 사람이 전체로 알기 때문이다. NIfTI는 끝난 시리즈가 남는다(시리즈 하나는 전부 아니면 없음). 다른 프로그램이 잡고 있어 끝내 못 지운 것은 `res['left']`에 넣고 화면에서 알린다(`lib_ex_remains`): 환자 영상이 말없이 남으면 안 된다. 창을 닫은 뒤이거나 프로그램이 죽으면 알릴 수가 없으므로, 내보내기는 시작할 때 `meta`의 `exports`에 적고 남은 것이 없거나 사용자가 안내를 보면 지운다. 남아 있는 기록은 다음 실행 때 한 번 알린다(`unfinished_exports`; 임시 폴더의 `alive` 파일이 10초 안에 갱신됐으면 다른 창이 아직 하는 중이라 건드리지 않는다; `alive`를 만든 **뒤에** `exports`에 적을 것 — 거꾸로면 그 사이에 켠 창이 진행 중인 작업을 끝난 것으로 보고 임시 폴더를 지운다)
- NIfTI: **위치가 확실할 때만 쓴다.** 아니면 `LEFT_OUT`의 이유로 빼고 알린다. 간격이 다르거나 기울어진 것을 보정하지 않는다. 화소는 저장된 값 그대로이고 rescale은 헤더에(`scl_slope`), 슬라이스마다 다르면 float32로 계산해 넣는다. 축 방향은 dcm2niix와 같다
- `.bvec`는 방향이 환자 좌표로 적힌 자료(표준 태그, Siemens, Philips)만. GE·Canon은 영상 좌표라 검증 없이 넣지 않았다. 가중 볼륨 중 하나라도 방향이 없으면 쓰지 않는다 (0을 채우면 텐서 계산이 조용히 틀린다)
- Philips MR: 우리 값은 화면 표시값(dcm2niix의 `-p n`)이고 dcm2niix의 기본값(`-p y`)은 신호 자체의 배율(2005,100E)까지 적용한 값이다. 그 비를 `series.csv`의 `philips_factor`에 적는다 (`_philips_factor`; 볼륨 안에서 하나로 정해지지 않으면 비운다)
- 폴더·파일 이름은 대상자 번호나 환자 ID와 날짜, ASCII만. 환자 이름은 이름에도 파일에도 넣지 않는다
- 한 시리즈가 몇십 초 걸릴 수 있다. 워커에 중지를 알리는 것은 임시 폴더의 파일(`job['stop']`)이고, `export_studies`의 감시 스레드가 만든다. 이 스레드는 NIfTI를 만드는 동안 풀이 유휴로 종료되지 않게 `get_executor`도 불러 둔다. NIfTI는 워커의 절반만 쓴다(`half`): 그 사이 검사를 열 수 있어야 한다. 진행률도 이 스레드가 올린다: 워커가 임시 폴더의 `pace-<pid>`에 만드는 중인 시리즈가 파일 몇 개만큼 됐는지 적고(`hv_nifti._teller`), `_Progress`가 끝난 것과 더한다. 숫자가 뒤로 가지 않게 한다
- 빼는 이유를 늘리면 `lib_ex_r_<코드>`를 5개 언어로 추가 (시험이 확인)
- 내보내는 중에 창을 닫으면 묻는다 (`DicomViewer.closeEvent` → `LibraryPage.may_close`)
- 확인한 방법: 공개 팬텀 자료 17종(Siemens, Philips, GE, Canon, Toshiba, UIH의 CT·MR)에서 화소(`-p n` 기준)·affine·b-value·방향을 dcm2niix와 비교하고 `philips_factor`를 곱한 값은 `-p y`와 비교, DICOMDIR은 pydicom `FileSet`과 dcmtk(`dcmdump`, `dcmmkdir`)로 확인. 변환 규칙을 고치면 다시 비교할 것

### 화면 (`hv_library_ui.py`)
- 왼쪽: 빠른 보기(전체/오늘/최근 7일/미확인/★) + 폴더 목록(개수, 오프라인 표시), 스캔 진행, `+ 폴더 추가…`, `⋯`(전체 재스캔, 색인 다시 만들기, 내보내기/가져오기, 라이브러리 데이터 모두 지우기, 지금 쓰는 색인 파일 경로)
- 폴더 계층: 등록 폴더를 펼치면 스터디가 들어 있는 하위 폴더가 디스크 구조 그대로(스터디 폴더까지, 그 아래 시리즈 폴더는 제외) 자연 정렬로 나온다. 보기 키는 `('quick', key)` / `('root', id)` / `('dir', id, 'a/b')` (트리에는 `('saved', 이름)`도 있다). 하위 항목은 펼칠 때만 만든다(`_attach_dirs` → `_fill_dirs`, 노드는 `_DirNode`), 펼친 상태는 `_expanded`에 두고 목록을 다시 만들 때 복원. 하위 폴더는 등록 대상이 아니라 필터일 뿐이다(우클릭: 다시 스캔 = 등록 폴더 전체, 탐색기에서 열기)
- 위치 열과 검색에 하위 폴더 이름이 들어간다 (`등록폴더 › 하위 › 폴더`) — 익명화돼 환자 이름이 같은 데이터도 폴더 이름으로 찾을 수 있다
- 목록의 열: `검사명`이 남는 폭을 갖고, 창이 좁으면 메모와 위치가 먼저 줄어든다(`_fit_table`, `_GIVING_WAY`; 둘 다 상세에 나온다). `검사명`은 252px(`_DESC_WIDTH`) 밑으로 줄지 않고, 모자라면 가로로 스크롤한다. 나머지 열은 값에 필요한 폭(`_WIDTHS`)이고, 제목이 더 길면 그만큼 넓어진다(`_fit_titles`; 언어마다 다르다). 200% 배율의 노트북(목록 1118px)에서 다섯 언어 모두 스크롤 없이 들어가지만, 영어와 스페인어는 12px밖에 남지 않으므로 열을 더 넓히면 거기서 스크롤이 생긴다. 정렬 화살표는 제목 위에 그린다(`_Header`) — 옆에 두면 끝 글자를 가린다. 경계를 끄는 동안에는 `dragged`가 그리기 전에 폭을 맞춘다. 사용자가 폭을 바꾼 열은 건드리지 않는다. 연구·교육 컬렉션은 고정 폭에 가로 스크롤
- 위: 검색(여러 단어 AND, 이름·ID·설명·메모·태그 등), 기간 칩, 모달리티 칩(있는 것만)
- 아래: 시리즈 썸네일(더블클릭 → 그 시리즈가 활성 패널), 상세(상태, ★, 태그, 메모 700 ms 자동 저장, 위치)
- 키: `Enter` 선택한 스터디 열기(여러 개면 탭 하나씩, 한 번에 `_OPEN_MANY_MAX`=6개까지, 포커스 행이 마지막에 열려 화면에 남음), 더블클릭 = 그 행만, `Esc` 검색 지우기, 표에서 글자 입력 → 검색 (`Backspace`는 검색어 끝 글자 지우기), `Ctrl+F`
- 표에서 한글(입력기) 입력: 편집할 것이 없는 표는 Qt가 입력기를 꺼서 첫 글자가 영문으로 들어온다. `eventFilter`가 표의 `InputMethodQuery`에 `ImEnabled=True`로 답해 입력기를 켜 두고, `InputMethod` 이벤트의 commit/preedit을 `_compose_search`가 검색란 끝에 넣는다 (조합 중인 글자는 `_ime_tail`). 조합이 끝나면(commit 있고 preedit 없음) 포커스를 검색란으로 넘긴다
  - **조합 중에는 표에서 포커스를 옮기거나 표를 숨기면 안 된다** — 음절이 깨지고 입력기가 꺼져 키가 죽는다. `ㄱ`은 어떤 검사와도 맞지 않으므로, `_update_stack`은 `_composing_on_list()`인 동안 "조건에 맞는 검사 없음" 화면으로 바꾸지 않고 빈 표를 둔다. 조합이 끝나면 `_compose_search`가 `_update_stack`을 다시 부른다
  - 합성 `QInputMethodEvent`는 숨겨진 표에도 도착한다. 그래서 테스트는 단계마다 표가 보이고 포커스가 있는지를 확인한다 (이벤트만 보내는 테스트는 실제 입력기의 실패를 잡지 못했다)
  - 한글 상태에서는 표 위의 `W`도 `ㅈ`으로 검색에 들어간다 (뷰어 전환은 탭 클릭 또는 영문 상태에서 `W`)
- `W`는 창 단위 `QAction` 단축키. 입력란에서는 글자로 들어간다. 라이브러리 화면에서는 뷰어 전용 액션(T, R, X, P, Space…)을 꺼 둔다 (`_viewer_actions`)
- 문자열은 `STRINGS`(ko/en/es/ja/zh, 키 `lib_*`)에 있고 시작할 때 `_TRANSLATIONS`에 합쳐진다. 언어를 추가하면 여기도 추가 (테스트가 키 일치를 검사)
- 스캐너 시그널은 워커 스레드에서 emit → GUI 스레드 슬롯. QPixmap은 GUI 스레드에서만

### 남은 단계
라이브러리로 따로 남은 것은 없다. 다음은 `docs/ROADMAP.md` 5절을 따른다: v4.9(주석 저장, 대표 영상, 다각형 ROI, 측정 내보내기) → 4.x 마감(확장 지점, 판을 고르는 빌드, 경계·네트워크 시험)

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

## 실행 환경
- Windows (개발/배포 대상)
- Python 3.10+
- `pip install pydicom pyqt6 numpy pylibjpeg` (라이브러리 색인은 표준 라이브러리 `sqlite3`만 사용)

## 배포
- `build.bat` 실행: 가상환경 생성 → 의존성 설치 → PyInstaller 빌드
- `HwangViewer.spec` 기준 단독 EXE 생성 (~50 MB)
- `build.bat onedir`: `dist\HwangViewer\` 폴더 + `dist\HwangViewer-win64.zip` (실행 시 %TEMP% 압축 해제가 없어 시작이 빠름)
- UPX 끔 (Qt DLL UPX 압축은 백신 오탐·시작 지연의 흔한 원인)
- Windows 파일 버전 정보: spec이 `APP_VERSION`을 읽어 생성
- Hidden imports: pydicom, pydicom.pixels.decoders.*, pylibjpeg, libjpeg, openjpeg, numpy
- Excludes: tkinter, matplotlib, scipy, pandas, PIL, PySide6, PyQt5
- C extension / .pyd 추가 시 spec 파일도 같이 수정 필요
- `hv_*.py`는 `dicom_viewer.py`가 import하므로 PyInstaller가 자동으로 포함 (spec 수정 불필요). 새 모듈이 들어간 one-file EXE 빌드는 Windows에서 확인함 (2026-12-25)
