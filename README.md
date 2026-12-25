# HwangViewer for Radiologic Presentation — v4.3.0

강의 자료(PPT) 제작에 최적화된 가볍고 빠른 Windows DICOM 뷰어.
레이아웃 자유, 갭줄이기, 확대, 축소, cross-link 가능하고, 전체화면 캡쳐, 선택화면 캡쳐 모두 가능하고 클립보드에 붙습니다.
`python dicom_viewer.py` 한 줄로 실행됩니다.
v4.3에서 DICOM 폴더를 등록해 스터디 목록으로 관리하는 **스터디 라이브러리**와, 여러 환자를 탭으로 동시에 여는 **스터디 탭**이 들어왔습니다.

![demo1](assets/pic1.gif)

---

## 설치

```bash
pip install -r requirements.txt
```

또는 직접:

```bash
pip install pydicom pyqt6 numpy pylibjpeg pylibjpeg-libjpeg pylibjpeg-openjpeg
```

## 실행

```bash
python dicom_viewer.py
python dicom_viewer.py "D:\PACS\CT_20260101"     # 폴더/파일을 바로 열기
```

탐색기에서 폴더를 `HwangViewer.exe` 아이콘 위에 끌어다 놓거나 '보내기' 메뉴로 보내도 바로 열립니다.

## EXE 빌드 (배포용)

```
방법 1: build.bat 더블클릭 (Windows)
        → dist\HwangViewer.exe 생성 (약 47 MB, Python 설치 불필요)
방법 2: build.bat onedir
        → dist\HwangViewer\ 폴더 + dist\HwangViewer-win64.zip
방법 3: .venv\Scripts\python.exe -m PyInstaller HwangViewer.spec
        (set HWANG_BUILD_MODE=onedir 이면 폴더형)
```

`build.bat`는 현재 폴더의 `.venv`를 자동으로 사용합니다. `.venv`가 없으면 새로 만들고, `requirements.txt`와 `pyinstaller`를 설치한 뒤 빌드합니다.

| 빌드 | 배포 | 특징 |
|------|------|------|
| 단일 파일 (기본) | `HwangViewer.exe` 하나 복사 | 실행할 때마다 %TEMP%에 압축을 풀어서 시작이 느림 (측정 PC에서 약 18초) |
| 폴더형 (`onedir`) | zip을 풀어서 폴더째 사용 | 압축 해제가 없어 시작이 빠름 (같은 PC에서 약 2초), **배포용으로 권장** |

둘 다 Python 없이 실행됩니다 (Windows 10/11 64-bit). UPX 압축은 백신 오탐과 시작 지연 때문에 끄고 빌드하며, EXE에는 파일 버전 정보(속성 → 자세히)가 들어갑니다.

### 설정·로그 위치

| 파일 | 위치 | 내용 |
|------|------|------|
| `settings.json` | `%APPDATA%\HwangViewer\` | 언어 설정 |
| `viewer.log` | `%APPDATA%\HwangViewer\` | 로딩 단계별 시간(`[TIMER]`) — 창 모드 EXE는 콘솔이 없으므로 여기서 확인 |
| `crash_log.txt` | `%APPDATA%\HwangViewer\` | 처리되지 않은 오류와 비정상 종료 기록 |
| `library.db` | `%LOCALAPPDATA%\HwangViewer\` | 스터디 라이브러리 색인 (등록한 폴더, 스터디 목록, 상태·메모·태그) |
| `thumbs\` | `%LOCALAPPDATA%\HwangViewer\` | 라이브러리 시리즈 썸네일 캐시 |

탐색기 주소창에 `%APPDATA%\HwangViewer` 또는 `%LOCALAPPDATA%\HwangViewer`를 입력하면 열립니다.

`library.db`와 `thumbs\`에는 **환자 이름·ID와 영상 썸네일이 들어 있습니다.** 공용 PC에서는 라이브러리 화면의 `⋯ → 라이브러리 데이터 모두 지우기…`로 지울 수 있습니다 (등록한 폴더의 DICOM 파일은 지워지지 않습니다). 색인은 네트워크 드라이브가 아닌 로컬 디스크에 두기 위해 `%LOCALAPPDATA%`를 씁니다.

---

## 라이선스

이 저장소의 소스 코드는 Apache License 2.0으로 배포됩니다. 사용, 수정, 배포가 가능하며 라이선스 고지와 저작권 표시를 유지해야 합니다. 자세한 내용은 `LICENSE` 파일을 참고하세요.

### 배포용 EXE와 GPL v3

릴리스의 `HwangViewer.exe`에는 GPL v3 라이브러리인 **PyQt6**와 **pylibjpeg-libjpeg**가 들어 있습니다. 그래서 **EXE 전체에는 [GNU GPL v3](https://www.gnu.org/licenses/gpl-3.0.html)가 적용됩니다.** EXE를 그대로, 또는 고쳐서 다시 배포할 때는 GPL v3에 따라 라이선스 고지를 유지하고 해당 버전의 소스도 받을 수 있게 해야 합니다. EXE를 사용하는 데에는 제한이 없습니다.

EXE의 소스는 이 저장소에서 같은 버전의 태그(예: `v4.3.0`)로 받을 수 있고, 빌드 방법은 `build.bat`과 `HwangViewer.spec`에 있습니다.

EXE에 들어 있는 주요 라이브러리:

| 라이브러리 | 라이선스 |
|------------|----------|
| [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) (Riverbank Computing) | GPL v3 (또는 상용 라이선스) |
| [pylibjpeg-libjpeg](https://github.com/pydicom/pylibjpeg-libjpeg) | GPL v3 |
| [Qt 6](https://www.qt.io/) (The Qt Company) | LGPL v3 |
| [PyQt6-sip](https://github.com/Python-SIP/sip) | BSD 2-Clause |
| [pydicom](https://github.com/pydicom/pydicom), [pylibjpeg](https://github.com/pydicom/pylibjpeg), [pylibjpeg-openjpeg](https://github.com/pydicom/pylibjpeg-openjpeg) | MIT |
| [NumPy](https://numpy.org/) | BSD 3-Clause 등 |

---

## 주요 기능

### 스터디 라이브러리 (`W` 키) — v4.3

DICOM 폴더를 등록해 두면 스터디 단위 목록으로 보여 주고, 골라서 바로 엽니다. `W` 키나 툴바 `📚 Library`로 목록과 뷰어를 오갑니다.

- **폴더 등록** — `+ 폴더 추가…`를 누르거나 폴더를 목록 위로 끌어다 놓습니다. 하위 폴더까지 백그라운드에서 색인하며, 색인하는 동안에도 목록과 뷰어를 쓸 수 있습니다.
- **폴더 계층** — 등록한 폴더 왼쪽의 화살표를 누르면(또는 더블클릭) 스터디가 들어 있는 하위 폴더가 탐색기와 같은 구조로 펼쳐집니다. 하위 폴더를 고르면 그 안의 스터디만 보입니다. 폴더 이름은 위치 열에 나오고 검색도 됩니다 (익명화된 데이터를 폴더 이름으로 찾을 때 유용).
- **원본은 건드리지 않음** — 등록한 폴더의 파일은 읽기만 합니다. `목록에서 제거`는 목록에서만 빼고 파일은 그대로 둡니다.
- **스터디 목록** — 환자 / ID / 성별·나이 / 검사일 / 종류 / 검사명 / 시리즈·영상 수 / 메모 / 위치. 열 제목을 눌러 정렬합니다.
- **검색과 필터** — 이름·ID·검사명·메모·태그를 여러 단어로 검색하고, 기간(오늘 / 7일 / 30일)과 종류(CT, MR…) 칩으로 좁힙니다. 왼쪽 빠른 보기에는 오늘, 최근 7일, 미확인, ★가 있습니다.
- **상태·★·태그·메모** — 미확인 / 진행 중 / 완료, 중요 표시, 태그, 메모를 스터디마다 남깁니다. 폴더를 다시 스캔하거나 색인을 다시 만들어도 남습니다.
- **시리즈 미리보기** — 스터디를 고르면 시리즈 썸네일이 나오고, 썸네일을 더블클릭하면 그 시리즈가 활성 패널로 열립니다.
- **외장 드라이브** — 연결이 끊긴 폴더의 스터디는 회색으로 남아 있고, 다시 연결하면 그대로 열립니다.
- **USB로 옮기기** — `⋯ → 라이브러리 내보내기…`로 `HwangViewer-library.db`를 프로그램(EXE)과 같은 폴더에 저장하면, 그 폴더의 프로그램은 시작할 때 이 파일을 라이브러리로 씁니다. 폴더째 USB에 담아 다른 PC에서 실행하면 목록·상태·메모가 그대로 나옵니다. DICOM 폴더도 같은 USB에 있으면 드라이브 문자가 바뀌어도 자동으로 찾습니다 (DICOM은 내보내기가 복사하지 않으니 직접 넣어 두세요). 이 파일에도 환자 이름·ID가 들어 있습니다.
- **가져오기** — `⋯ → 라이브러리 가져오기…`로 다른 라이브러리 파일의 폴더 목록과 상태·메모·태그를 지금 라이브러리에 합칩니다.
- 다시 실행하면 바뀐 파일만 다시 읽습니다. 등록된 폴더가 있으면 라이브러리 화면으로 시작합니다 (경로를 주고 실행하면 뷰어로 바로 엽니다).

| 키 | 기능 |
|----|------|
| `W` | 라이브러리 ↔ 뷰어 |
| `Enter` | 선택한 스터디 열기 (여러 개를 선택했으면 탭 하나씩, 한 번에 6개까지) |
| 더블클릭 | 그 스터디 열기 |
| 글자 입력 / `Ctrl+F` | 검색 (목록에서 바로 치면 됩니다. 한글도 첫 글자부터 들어갑니다) |
| `Backspace` | 목록에서: 검색어 마지막 글자 지우기 |
| `Esc` | 검색 지우기 |

한글 입력 상태에서는 목록 위의 `W`도 글자(`ㅈ`)로 들어갑니다. 뷰어로 가려면 탭을 누르거나 한/영을 영문으로 바꾼 뒤 `W`를 누릅니다.

### 스터디 탭 (여러 환자 동시에 열기) — v4.3

툴바 아래 탭 줄에 `📚 라이브러리`와 열린 스터디가 탭으로 나란히 놓입니다. 스터디를 열 때마다(라이브러리, `Open Folder`, 드래그&드롭) 탭이 하나씩 생기고, 탭을 눌러 환자 사이를 오갑니다.

- **탭마다 상태 유지** — 레이아웃, W/L, 줌, 패닝, 측정·ROI, b-value 필터, 동기화 그룹이 탭별로 그대로 남습니다.
- **이미 열린 스터디** — 다시 열면 새로 읽지 않고 그 탭으로 이동합니다.
- **탭 이름** — `환자명 · 종류 · 검사일`. 환자가 여럿인 폴더를 통째로 열면 `폴더명 (N명)`. 탭 위에 마우스를 올리면 ID, 검사명, 시리즈·영상 수가 나옵니다.
- **닫기** — 탭의 `✕`, 가운데 클릭, `Ctrl+W`. 탭 우클릭 → 다른 탭 모두 닫기 / 모든 탭 닫기. 마지막 탭을 닫으면 라이브러리로 돌아갑니다.
- **`C`로 닫기** — 뷰어에서 `C`를 누르면 현재 탭 아래에 선택 창이 뜹니다. `C`를 한 번 더(또는 `Enter`) 누르면 이 환자만, `A`를 누르면 열린 환자를 모두 닫습니다. `Esc`는 취소. 닫으면 그 탭의 측정·ROI가 사라지므로 탭이 하나여도 한 번 묻습니다.
- **폴더 여러 개 드롭** — 폴더를 여러 개 한꺼번에 끌어다 놓으면 탭 하나씩 엽니다.
- **메모리** — 보고 있지 않은 탭의 디코딩된 영상은 비우고, 탭으로 돌아오면 다시 읽습니다. 탭은 10개까지 열 수 있고, 넘으면 가장 오래 보지 않은 탭을 닫을지 묻습니다.
- 새 탭의 레이아웃은 시리즈 수에 맞춰 자동으로 정합니다. 직전 탭에서 레이아웃을 직접 골랐다면 그 레이아웃을 이어받습니다.

| 키 | 기능 |
|----|------|
| `Ctrl+W` | 현재 스터디 탭 닫기 |
| `C` → `C` / `A` | 닫기 선택: 이 환자만 / 모든 환자 |
| `Ctrl+Tab` / `Ctrl+PgDn` | 다음 탭 |
| `Ctrl+Shift+Tab` / `Ctrl+PgUp` | 이전 탭 |

이름 붙인 스터디 묶음(컬렉션), 연구·교육용 필드와 익명화 사본은 다음 단계입니다 (아래 개발예정).

### 툴바 구성

두 줄 툴바로 모든 기능에 마우스 한 번으로 접근 가능합니다.

**Row 1 — 파일 / 레이아웃 / 시리즈**

| 버튼 | 기능 |
|------|------|
| `📚 Library` | 스터디 라이브러리 ↔ 뷰어 전환 |
| `📂 File` | DICOM 파일 열기 |
| `📁 Folder` | DICOM 폴더 열기 |
| `⊞ Layout ▾` | 레이아웃 드롭다운 선택 (9가지) |
| `⊞ Fill` | 현재 레이아웃에 남은 시리즈 자동 채우기 |
| `◀` / `▶` | 시리즈 페이지 이동 |

**Row 2 — 뷰 모드 / 캡처 / 저장**

| 버튼 | 기능 |
|------|------|
| `🏷️ Tags` | DICOM 태그 오버레이 ON/OFF |
| `↺ W/L` | 활성 패널 Window Level/Width 리셋 |
| `↺ Pos` | 모든 패널 Gap / Zoom / Pan 리셋 |
| `✣ X-ref` | Cross-reference 모드 ON/OFF |
| `✋ Pan` | Panning 모드 ON/OFF |
| `📋 Copy Img` | 활성 패널 클립보드 복사 |
| `🗂️ Copy Scr` | 전체 화면 클립보드 복사 |
| `✂️ Copy Area` | 영역 선택 클립보드 복사 |
| `💾 Save Img` | 활성 패널 PNG/JPG 저장 |
| `💾 Save Scr` | 전체 화면 PNG/JPG 저장 |

툴바는 **DPI-adaptive** — Windows 125%/150%/200% 디스플레이 스케일링에서 폰트와 아이콘 크기가 자동 조정됩니다.

### 단축키 도움말 (`F1`)

`F1` 또는 메뉴 `Help → Keyboard & Mouse Shortcuts...` 를 누르면 현재 선택된 언어로 전체 단축키 목록을 보여주는 스크롤 가능한 다이얼로그가 열립니다.

### 9가지 레이아웃

| 단축키 | 레이아웃 |
|--------|---------|
| `Ctrl+1` | 1×1 |
| `Ctrl+2` | 2×2 |
| `Ctrl+3` | 3×3 |

툴바 `⊞ Layout ▾` 드롭다운으로 9개 (1×1 / 1×2 / 1×3 / 2×1 / 2×2 / 2×3 / 3×1 / 3×2 / 3×3) 선택. `Space` 또는 패널 더블클릭으로 1×1 ↔ 다중 패널 토글.

### 시리즈 사이드바 & 자동 그룹핑

- 폴더 드롭 시 statusBar 좌측에 **진행률 표시줄** (Header scan → Thumbnails)
- **SeriesInstanceUID 기준 자동 그룹핑** — 시리즈 목록은 SeriesNumber 오름차순 정렬
- 각 항목: `[번호] 설명 (슬라이스 수)` 형식 (예: `[12] T1 AXIAL (43)`)
- 시리즈마다 **가운데 슬라이스 썸네일** 144×144 자동 생성
- ▲ ▼ **삼각형 버튼**으로 사이드바 스크롤 (길게 누르면 연속)
- 툴바 `◀ ▶`로 페이지 이동
- **1개 시리즈 + 다중 패널**: 같은 시리즈를 모든 패널에 균등 분배
- **여러 시리즈**: 각 패널에 다른 시리즈 자동 배치. 시리즈 수 ≥ 7개면 자동으로 `3×3`

### 다국어 지원

메뉴 `Language`에서 실시간 언어 전환. 선택 언어는 `%APPDATA%\HwangViewer\settings.json`에 자동 저장 (EXE에서도 유지).

| 코드 | 언어 |
|------|------|
| `ko` | 한국어 (기본값) |
| `en` | English |
| `es` | Español |
| `ja` | 日本語 |
| `zh` | 中文 |

### DWI b-value 필터링

Multi-b-value DWI 시리즈를 열면 패널 좌상단에 **b-value 배지**가 자동으로 나타납니다.

- 배지 클릭 → 해당 b-value 슬라이스만 필터링 (예: `b0`, `b1000`, `b2000`)
- `b▾` / `b▸` 토글로 배지 접기/펼치기
- **해부학적 위치 보존 스크롤** — 인터리브 DWI에서 스크롤 시 b-value 전환 없음
- Cross-reference 동기화도 b-value 필터와 함께 정상 작동

### 영상 조작

| 동작 | 기능 |
|------|------|
| **좌클릭 드래그 ↕** | 슬라이스 이동 (10px당 1장) |
| **우클릭 드래그 ↔** | Window Width |
| **우클릭 드래그 ↕** | Window Level |
| **가운데 드래그 ↕** | 확대/축소 (5px당 1단계) |
| **스크롤 휠** | 슬라이스 이동 |
| `Ctrl` + 휠 | 확대/축소 (1.15배) |
| `R` | 활성 패널 W/L 리셋 (zoom/pan 유지) |
| `Ctrl+G` | **Reset Position** — 모든 패널 Gap / Zoom / Pan / W/L 전체 리셋 |

오버랩/줌 상태에서도 마우스 커서 위치의 패널이 자동으로 활성/조작됨 (z-order 기반 hit-test).

### Panning 모드 (`P` 키)

| 동작 | 기능 |
|------|------|
| `P` 또는 툴바 `✋ Pan` | 모드 ON/OFF |
| 모드 ON + 좌클릭 드래그 | 영상 위치 이동 (1:1 비율) |
| 자석 효과 | 인접 패널 이미지 가장자리 3px 이내에 자동 정렬 |

### 패널 갭 / 오버랩

| 동작 | 기능 |
|------|------|
| **Shift + 좌클릭 드래그** | 패널을 가운데/바깥 이동 (한 번에 한 축) |
| `Ctrl+G` | Reset Position |
| View → 이미지 이동 설정... | 픽셀 수동 입력 |

**Two-Phase 오버랩**: letterbox 축소 → 이미지 인접 → 실제 오버랩 순으로 진행.
확대해도 갭 유지 (letterbox 클리핑).

### Cross-reference (`X` 키)

- 패널 좌클릭 → 3D 월드 좌표 계산
- 다른 패널들이 자동으로 가장 가까운 슬라이스로 이동 + 시안 십자선/원
- Axial ↔ Sagittal ↔ Coronal 간에도 작동

### DICOM 태그 오버레이 (`T` 키)

| 위치 | 표시 |
|------|------|
| 상단 좌 | 환자명 / ID / 성별·나이 / 검사일 / Modality |
| 상단 우 | Series Description / Sequence / Series # |
| 하단 좌 | Img/Total / Loc / Thickness / Pixel / 해상도 |
| 하단 우 | TR / TE / FA (MRI), kV / mA (CT) |
| 항상 | WL / WW / Zoom 배율 |

### 캡처 / 클립보드

| 단축키 | 기능 |
|--------|------|
| `Ctrl+C` | 활성 패널 → 클립보드 |
| `Ctrl+Shift+C` | 전체 화면 → 클립보드 (테두리·사이드바·툴바 자동 제외) |
| `Ctrl+Alt+C` | 영역 선택 → 클립보드 (사각형 드래그, Esc 취소) |
| `Ctrl+S` | 활성 패널 PNG/JPG 저장 |
| `Ctrl+Shift+S` | 전체 화면 PNG/JPG 저장 |

활성 패널 파란 테두리 + Cross-reference 십자선은 **모든 캡처에서 자동 제거**.
HiDPI(125%/150%/200% 스케일) 환경에서도 영역 정확히 캡처.

---

## 전체 단축키

| 키 | 기능 |
|----|------|
| `F1` | 단축키 도움말 다이얼로그 |
| `W` | 스터디 라이브러리 ↔ 뷰어 |
| `Ctrl+W` | 현재 스터디 탭 닫기 |
| `C` | 닫기 선택 창: 다시 `C`(또는 `Enter`) = 이 환자만, `A` = 모든 환자, `Esc` = 취소 |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | 다음 / 이전 탭 (`Ctrl+PgDn` / `Ctrl+PgUp`도 가능) |
| `Space` | 1×1 ↔ 다중 패널 토글 |
| `P` | Panning ON/OFF |
| `X` | Cross-reference ON/OFF |
| `T` | DICOM 태그 오버레이 ON/OFF |
| `R` | W/L 리셋 (활성 패널만) |
| `Ctrl+G` | Reset Position (전체) |
| `Ctrl+1/2/3` | 1×1 / 2×2 / 3×3 |
| `Ctrl+C` / `Ctrl+Shift+C` / `Ctrl+Alt+C` | Copy Image / Screen / Area |
| `Ctrl+S` / `Ctrl+Shift+S` | Save Image / Screen |
| `Ctrl+O` / `Ctrl+Shift+O` | Open File / Folder |
| `↑↓←→` | 슬라이스 이동 |
| **Shift + 좌클릭 드래그** | 패널 갭 조절 |
| **우클릭 드래그** | WW (↔) / WL (↕) |
| **가운데 버튼 드래그** | 확대/축소 |

---

## 파일 구성

```
dicom_viewer.py    — 메인 창과 뷰어 (~6300줄), 실행 파일
hv_dicom.py        — DICOM 읽기 헬퍼 (헤더, 픽셀, 파일 수집)
hv_library.py      — 스터디 라이브러리 색인 (SQLite)
hv_library_ui.py   — 스터디 라이브러리 화면
tests/             — 자동 테스트 (python -m unittest discover -s tests)
settings.json      — 예전 언어 설정 위치 (지금은 %APPDATA%\HwangViewer\, 처음 한 번 읽어서 이어받음)
HwangViewer.spec   — PyInstaller 빌드 설정
build.bat          — Windows EXE 빌드 스크립트 (build.bat onedir: 폴더형)
.gitattributes     — .bat 파일을 항상 CRLF로 체크아웃
requirements.txt   — 의존 패키지
README.md          — 본 문서
```

---

## 앞으로의 개발예정
### 스터디 라이브러리

1. ~~스터디 목록 — 폴더 등록, 폴더 계층, 색인, 검색·필터, 상태·메모·태그~~ + ~~라이브러리 내보내기/가져오기~~ + ~~뷰어 스터디 탭~~ (v4.3.0)
2. **컬렉션** — 과제별로 이름 붙인 스터디 묶음. 스터디를 복사해 넣고(중복 제거), 이름 바꾸기·삭제·폴더로 내보내기
3. **연구·교육** — 컬렉션 유형별 필드(연구: 가명 번호·포함/제외·군, 교육: 병력·소견·진단·감별진단), 진단 가리기, 익명화 사본, CSV 내보내기
4. DICOMDIR / NIfTI 내보내기, 저장된 필터

### V4.x

#### 버그/UI 픽스
- 다른 창 measurement 할 때 좌클릭 두번 해야 동일 measurement 가능한 거 수정
  
#### Multiple ROI at group selection
- Group selection시 ROI를 하나에서만 그리면 동시에 그려짐
- native DICOM 좌표에 맞게

#### Measurements Export to CSV
- Measured ROI, length 등을 CSV 로 추출
- 연구 데이터 확보에 용이

### V5
- Radiomics module 개발
- 본격적 연구 이전 testing
- 통계적 지원 

---

## v4.3.0 변경 사항 (v4.2.1 대비)

스터디 라이브러리와 스터디 탭이 들어온 버전입니다. 영상 조작(W/L, 줌, 측정, 캡처)과 기존 단축키는 v4.2.1과 같습니다.

### 새 기능

- **스터디 라이브러리** (`W`) — 등록한 DICOM 폴더를 스터디 단위로 색인해 목록으로 보여 줍니다. 검색·기간·종류 필터, 상태·★·태그·메모. 원본 폴더는 읽기만 합니다. 자세한 내용은 위 "스터디 라이브러리" 참고.
- **폴더 계층** — 등록한 폴더 아래 하위 폴더를 트리로 펼쳐 고를 수 있고, 폴더 이름으로도 검색됩니다.
- **라이브러리 내보내기 / 가져오기** — 색인을 파일 하나(`HwangViewer-library.db`)로 내보내 프로그램 폴더와 함께 USB로 옮기거나, 다른 라이브러리 파일을 지금 라이브러리에 합칩니다.
- **스터디 탭** — 여러 환자를 탭으로 동시에 열고, 탭마다 레이아웃·W/L·줌·측정을 유지합니다 (10개까지). 자세한 내용은 위 "스터디 탭" 참고.
- **`C`로 닫기** — 뷰어에서 `C` → 다시 `C`(이 환자만) 또는 `A`(모든 환자).
- **목록에서 바로 검색** — 스터디 목록에서 글자를 치면 검색란으로 들어갑니다. 한글 입력 상태에서도 첫 글자부터 한글로 들어갑니다 (전에는 첫 글자가 영문으로 들어갔습니다). 목록에서 `Backspace`는 검색어의 마지막 글자를 지웁니다.

### 바뀐 동작

- 등록된 폴더가 있으면 라이브러리 화면으로 시작합니다. 경로를 주고 실행하면(exe에 폴더 드롭, 보내기 메뉴) 전처럼 뷰어로 바로 엽니다.
- 스터디를 열면 보던 스터디를 대체하지 않고 탭이 하나 더 생깁니다. 이미 열린 스터디는 다시 읽지 않고 그 탭으로 갑니다.
- 한글 입력 상태에서는 라이브러리 목록 위의 `W`가 글자(`ㅈ`)로 검색란에 들어갑니다 (`정…`처럼 ㅈ으로 시작하는 이름을 칠 수 있어야 하기 때문). 뷰어 화면의 `W`, `C`, `T`, `X`는 한글 상태에서도 그대로 단축키입니다.
- 색인과 썸네일 캐시가 `%LOCALAPPDATA%\HwangViewer\`에 생깁니다. **환자 이름·ID가 들어 있습니다** (위 "설정·로그 위치" 참고).

### 내부

- **소스 분리** — DICOM 읽기 헬퍼를 `hv_dicom.py`로 옮기고, 라이브러리를 `hv_library.py` / `hv_library_ui.py`에 두었습니다.
- **헤더 캐시 상한** — 다시 열 때 헤더 스캔을 건너뛰는 캐시를 최근 6개까지만 유지합니다 (여러 스터디를 계속 열어도 메모리가 늘지 않게).
- **자동 테스트** — `tests/` 70개 (색인 34개, 라이브러리 화면 22개, 뷰어 탭 14개). 합성 DICOM만 씁니다: `python -m unittest discover -s tests`

### 확인한 범위

- 자동 테스트는 macOS와 Windows(Python 3.12)에서 통과했습니다.
- Windows에서 one-file EXE로 확인: 라이브러리 내보내기/가져오기, 폴더 계층, 스터디 탭, `C`로 닫기.
- 한글 입력은 Windows에서 소스로 실행해 Microsoft 한글 입력기로 확인했습니다. 일본어·중국어 입력기로는 확인하지 못했습니다.

---

## v4.2.1 변경 사항 (v4.2 대비)

Windows에서의 버그 수정과 속도 개선이 중심인 버전입니다. 화면 구성과 단축키는 v4.2와 같습니다.

### 버그 수정

- **`.dcm` 파일이 두 번씩 읽히던 문제** — Windows는 파일명 대소문자를 구분하지 않아 `*.dcm`과 `*.DCM` 검색이 같은 파일을 모두 찾았습니다. 헤더 스캔이 두 배로 걸리고 슬라이스가 두 장씩 보였습니다. 이제 폴더를 한 번만 훑고 확장자를 대소문자 구분 없이 비교합니다.
- **PACS CD/USB의 프로그램 파일이 `unknown` 시리즈로 뜨던 문제** — 뷰어 프로그램(`.exe`, `.dll`), `autorun.inf`, `DICOMDIR`, html 등을 건너뛰고, 영상 헤더가 아닌 파일은 버립니다.
- **EXE에서 언어 설정이 저장되지 않던 문제** — 설정을 `%APPDATA%\HwangViewer\settings.json`에 저장합니다.

### 속도

- **워커 프로세스를 미리 띄워 재사용** — Windows는 프로세스 생성 비용이 커서, 폴더를 열 때마다 워커를 새로 만들던 시간이 길었습니다. 앱 시작, Open 대화상자, 드래그 진입 시점에 백그라운드로 미리 띄우고 3분간 안 쓰면 정리합니다. 헤더는 묶음 단위로 보내 프로세스 간 통신을 줄였습니다. 워커는 최대 8개입니다.
- **EXE 워커가 Qt를 로드하지 않음** — 워커 시작이 빨라지고 워커당 메모리가 줄었습니다.
- **썸네일 병렬 생성** — 시리즈별 중간 슬라이스 디코딩을 워커에서 동시에 처리합니다.
- **스크롤 미리읽기** — 스크롤 방향으로 앞 4장, 뒤 2장을 백그라운드에서 미리 디코딩합니다. 압축 DICOM이나 네트워크 드라이브에서도 끊김이 줄었습니다. 픽셀 캐시는 패널당 40장 또는 192 MB로 제한하고, 현재 위치에서 먼 슬라이스부터 비웁니다.

Windows 10 PC(논리 코어 12개)에서 합성 DICOM으로 잰 결과입니다. 데이터와 PC에 따라 달라집니다.

| 항목 | v4.2 | v4.2.1 |
|------|------|--------|
| 600장(6시리즈) 폴더 열기 | 2.6초 | 0.7초 |
| 압축(JPEG 2000) 36장 폴더 열기 | 1.9초 | 0.35초 |
| 스크롤 한 장 (중앙값) | 122 ms | 9 ms |

### 안정성 / 배포

- 처리되지 않은 오류를 `crash_log.txt`에 남기고 앱을 종료하지 않습니다 (상태바에 안내).
- `[TIMER]` 로그를 `viewer.log`에도 기록합니다.
- `build.bat onedir` 폴더형 빌드, UPX 끔, EXE 파일 버전 정보.
- 명령줄 인자(또는 exe 아이콘에 폴더 드롭)로 바로 열기.

---

## v4.2 변경 사항 (v4.1 대비)

### 그룹 선택 ROI 동기화

- **Ctrl+클릭**으로 여러 패널을 선택한 상태에서 한 패널에 ROI를 그리면, 선택된 모든 패널의 DICOM 물리좌표 기준 동일 위치·크기에 ROI가 자동 생성되고 각 패널의 통계값이 독립적으로 측정됩니다.
- ADC/DWI 혼합 그룹에서 ROI 동기화 시 WL/WW가 변경되지 않도록 수정했습니다.
- DWI 패널은 b-value 동기화 시 현재 b-value를 유지하는 슬라이스를 선택합니다.

### Multi-b-value DWI ROI 전파

- Multi-b-value DWI 패널에서 특정 b-value로 ROI를 그리면, 같은 z-위치의 모든 b-value 슬라이스에 동일한 ROI와 통계값이 자동으로 전파됩니다.
- b-value 전환 시 z-축 위치(해부학적 위치)가 보존됩니다. 이전에는 b-value 변경 시 첫 번째 슬라이스로 이동하는 버그가 있었습니다.

### Annotation UX 개선

- Annotation 모드에서 다른 패널을 클릭하면 패널 전환과 동시에 즉시 드로잉이 시작됩니다. 이전에는 첫 번째 클릭은 패널 활성화에만 사용되어 두 번 클릭해야 했습니다.

---

## v4.1 변경 사항 (v4.0 대비)

### Annotation 편집성 강화

- 기존 annotation을 툴 선택 없이 직접 클릭/드래그해서 다시 이동할 수 있습니다.
- ROI, length, arrow, text annotation 모두 직접 이동을 지원합니다.
- ROI를 이동하면 현재 위치 기준으로 통계값을 다시 계산합니다.
- ROI 통계 박스와 length label 박스는 본체와 별도로 위치를 드래그 조정할 수 있습니다.
- `CLR Ann`은 활성 패널 annotation 삭제, `CLR All Ann`은 전체 패널 annotation 삭제로 분리했습니다.

### Overlay 표시 개선

- `T` 키가 3단계로 동작합니다: DICOM header + annotation 표시 → annotation만 표시 → 모두 숨김.
- DICOM overlay의 `Pixel`, image size, `WL/WW/Zoom` 라인에서 깨지던 곱하기 표기를 `x`로 정리했습니다.

### UI 및 실행 안정화

- 기존 toolbar는 아이콘 문자와 텍스트를 함께 표시하고, annotation 기능에는 전용 그림 아이콘을 추가했습니다.
- toolbar font를 줄이고 row overflow 배치를 보정했습니다.
- `run_viewer.bat` 실행 시 콘솔을 UTF-8로 맞춰 `[TIMER]` 한글 로그가 깨지지 않도록 했습니다.

---

## v4.0 변경 사항 (v3.11 대비)

### 새 기능

- **Annotation overlay** — 영상 위에 별도 overlay layer로 annotation을 표시합니다. Zoom, pan, layout 변경 시 원본 image 좌표계를 기준으로 다시 그립니다.
- **Size measurement** — 두 점 사이 길이를 측정합니다. `PixelSpacing`이 있으면 mm, 없으면 px 단위로 표시합니다.
- **Arrow annotation** — 드래그 방향으로 화살표를 그립니다.
- **Text annotation** — 클릭 위치에 텍스트 label을 추가합니다.
- **Ellipse ROI** — 드래그한 방향과 크기에 따라 원형 또는 타원형 ROI를 그리고 통계를 표시합니다.
- **ROI statistics** — ROI 면적, mean, min, max, SD를 표시합니다. CT는 HU, 그 외 modality는 SI로 표시합니다.

### 조작

- Toolbar의 `Measure`, `Arrow`, `Text`, `ROI` 중 하나를 선택한 뒤 영상 위에서 클릭/드래그합니다.
- `Delete` 또는 `Backspace`로 현재 slice의 마지막 annotation을 삭제합니다.
- `Clear Ann`으로 활성 패널의 annotation을 모두 지웁니다.
- `Esc`로 annotation tool을 끕니다.

## v3.11 변경 사항 (v3.1 대비)

### 새 기능

- **툴바 폰트 자동 확장** — 한 줄 툴바에 여백이 있을 때 폰트를 키워서 공간을 채움. 여백이 부족하면 두 줄로 전환하는 기존 동작 유지
- **Shift+클릭 그룹 동기화 토글** — Shift+드래그(갭 조절)와 구분하여 Shift+클릭(드래그 없음) 시 ∞ 그룹 sync 추가/제거
- **∞ 동기화 배지 위치 변경** — 우하단 → 좌상단. 오버랩 모드에서 우측이 덮여도 배지가 항상 보임

### 버그 수정

- **∞ 동기화 배지 손 모양 커서** — 배지에 마우스 올리면 `PointingHandCursor` 표시 (이전엔 부모 패널 커서 그대로)
- **오버랩 모드 좌측 컬럼 클릭 정확도** — Shift+드래그로 패널을 겹치기 직전까지 좁혔을 때 좌측 컬럼 클릭이 가운데 컬럼으로 오인되던 문제 수정. `children()` z-order 기반 hit-test 적용

---

## v3.1 변경 사항 (v3.0 대비)

### 성능 개선

- **헤더 스캔 ProcessPoolExecutor 적용** — `ThreadPoolExecutor(8)` → `ProcessPoolExecutor(cpu_count)`. Python GIL 우회로 pydicom 파싱이 진짜 병렬로 동작. 3682파일 기준 34s → ~5s (CPU 코어 수에 따라 상이)
- **폴더 경로 기반 헤더 캐시** — 같은 폴더를 두 번째 열 때 1단계 스캔 전체 스킵, 즉시 로드. 파일 수 변경 시 자동 무효화
- **PyInstaller EXE 호환** — `multiprocessing.freeze_support()` 추가로 EXE 빌드에서도 ProcessPoolExecutor 정상 작동

### 타이머 출력 개선

```
[TIMER] 1단계 헤더 스캔:    0.000s  (3682파일, 3650성공) [캐시 히트]
```

---

## v3.0 변경 사항 (v2.1 대비)

### 새 기능

- **다국어 지원** — 한국어·영어·스페인어·일본어·중국어 실시간 전환. `Language` 메뉴에서 선택, `settings.json`에 자동 저장
- **단축키 도움말 다이얼로그 (`F1`)** — 현재 언어에 맞는 전체 단축키 목록을 스크롤 가능한 다이얼로그로 표시
- **DPI-adaptive 툴바** — Windows 125%/150%/200% 디스플레이 스케일링 환경에서 폰트·아이콘 크기 자동 조정. 텍스트 클리핑 방지 anti-clipping 로직 포함
- **두 줄 툴바** — Row 1(파일/레이아웃/시리즈)과 Row 2(뷰모드/캡처/저장)로 분리, 전체 기능을 버튼 한 번으로 접근
- **DWI b-value 필터링** — Multi-b-value DWI에서 b-value 배지 자동 표시 및 필터링, 해부학적 위치 보존 스크롤
- **시리즈 자동 그룹핑** — SeriesInstanceUID 기준 그룹, SeriesNumber 정렬

### 버그 수정

- **인터리브 DWI 슬라이스 점프 수정** — 휠 스크롤 시 b-value 의도치 않은 전환 방지
- **Cross-reference 브로드캐스트 루프 방지** — 다중 패널 동기화 스크롤 무한 루프 수정

---

## v2.1 변경 사항 (v2 대비)

### 새 기능
- **Panning 모드** (`P` 키) — 확대/갭 조절 후 영상 위치 미세 조정 + 인접 패널 가장자리 자석 정렬
- **Reset Position** (`Ctrl+G`) — 갭/zoom/pan/WL 전체 리셋
- **Copy Area** (`Ctrl+Alt+C`) — 화면에서 사각형 영역 직접 선택하여 클립보드 복사, HiDPI 정확도 보정
- **Reset W/L** (`R`) — 활성 패널의 W/L만 리셋, zoom/pan 유지

### 정확도 / UX 개선
- **z-order 기반 hit-test** — 갭 줄임/오버랩 상태에서 마우스 커서 위 패널 정확히 활성화
- **Zoom 시 letterbox 클리핑** — 확대해도 인접 패널 영역 침범 안 함
- **Cross-ref 좌표 정확도** — zoom + pan 후에도 정확한 클릭 위치 반영
- **HiDPI 영역 캡처 보정** — Windows 디스플레이 스케일링 환경에서 정확한 영역 캡처

### 안정성
- 마우스 이벤트 forwarding을 직접 method dispatch 방식으로 (PyQt6 버전 호환성)
- 빌드 스크립트 ASCII + CRLF (Windows cmd 인코딩 문제 방지)
