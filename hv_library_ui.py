"""The library page: a study list over the folders the user registered.

It is shown in place of the viewer (the main window switches between the two).
Everything it knows comes from hv_library.Library; opening a study is a signal
the main window answers by loading the files into the viewer.

The host passes in what this module must not import from dicom_viewer.py
(which runs as __main__): the tr() function and access to the worker pool.
"""

import csv
import hashlib
import math
import os
import re
import sqlite3
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait as wait_for
from datetime import date, datetime, timedelta
from functools import partial

from PyQt6.QtCore import (
    Qt, QObject, pyqtSignal, QAbstractTableModel, QModelIndex, QPoint, QPointF,
    QSortFilterProxyModel, QSize, QTimer, QUrl, QEvent, QRect, QRectF,
    QItemSelectionModel, QFile, QMimeData, QStandardPaths,
)
from PyQt6.QtGui import (
    QColor, QFont, QIcon, QImage, QPainter, QPixmap, QPen, QBrush,
    QDesktopServices, QKeySequence, QShortcut, QFontMetricsF, QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QLineEdit, QPushButton,
    QTreeWidget, QTreeWidgetItem, QTableView, QHeaderView, QAbstractItemView,
    QListWidget, QListWidgetItem, QListView, QPlainTextEdit, QSplitter,
    QStackedWidget, QButtonGroup, QMenu, QFileDialog, QMessageBox,
    QInputDialog, QFrame, QSizePolicy, QGridLayout, QDialog, QDialogButtonBox,
    QComboBox, QScrollArea, QStyle, QStyleOptionHeader,
)

from hv_dicom import _thumbnail
from hv_library import (
    Library, NoLinkingKey, STATUS_UNREAD, STATUS_ACTIVE, STATUS_DONE, PORTABLE_NAME,
    _is_inside, anon_prefix,
)
import hv_anonymize as hva
import hv_collection as hvc
import hv_export as hve
import hv_xlsx
from hv_review_ui import ReviewDialog

THUMB_PX        = 144
_THUMB_KEEP     = 6000     # thumbnail files kept on disk
_THUMB_TRIM_TO  = 5000
_OPEN_MANY_MAX  = 6        # studies opened by one Enter on a multiple selection
_READ_WAIT      = 4.5      # s; Windows calls a window "not responding" after 5
_BIN_WAITS      = (0.2, 0.4, 0.6)    # s, between tries to move something to the recycle bin
_STUDIES_MIME   = 'application/x-hwangviewer-studies'    # study UIDs dragged from the list
_COLLECTIONS_DIR = 'HwangViewer Library'                  # where collections are kept by default

(C_STATUS, C_PATIENT, C_ID, C_SEXAGE, C_DATE, C_MOD, C_DESC,
 C_COUNTS, C_MEMO, C_LOC) = range(10)
_COL_KEYS = ('', 'lib_col_patient', 'lib_col_id', 'lib_col_sexage', 'lib_col_date',
             'lib_col_mod', 'lib_col_desc', 'lib_col_counts', 'lib_col_memo', 'lib_col_loc')
# Of the fields of a research or teaching collection, those that are columns
# while the list shows one -> their width.
_FIELD_COLS = {
    'research': {'subject': 110, 'group': 110, 'timepoint': 100, 'decision': 130},
    'teaching': {'title': 210, 'diagnosis': 170, 'level': 70, 'category': 110}}
_COL_FIELDS = dict(enumerate((f for cols in _FIELD_COLS.values() for f in cols), len(_COL_KEYS)))
_COL_KEYS += tuple(f'lib_f_{f}' for f in _COL_FIELDS.values())
_DETAIL_WIDTH = 370         # where it stands below the list
# Width that the values of the other columns take.  Wider where the title is.
_WIDTHS = {C_STATUS: 58, C_PATIENT: 166, C_ID: 112, C_SEXAGE: 78, C_DATE: 102, C_MOD: 72,
           C_COUNTS: 108, **{c: cols[f] for c, f in _COL_FIELDS.items()
                             for cols in _FIELD_COLS.values() if f in cols}}
# (least, usual) width of the columns that make room for the description in a
# narrow window; what is in them is in the details of the study as well.
_GIVING_WAY = {C_MEMO: (72, 220), C_LOC: (80, 170)}
_DESC_WIDTH = 252           # never less: then the list scrolls sideways
# Fields that say the same of many studies, and are entered for all that are selected.
_FIELDS_FOR_MANY = {'group', 'timepoint', 'decision', 'reason', 'level', 'category'}
# What gives a teaching case away.  While diagnoses are hidden these are, and
# with them the study's description, tags and memo.
_ANSWERS = ('title', 'findings', 'diagnosis', 'differential', 'discussion')
_STATUS_KEYS = {STATUS_UNREAD: 'lib_st_unread', STATUS_ACTIVE: 'lib_st_active',
                STATUS_DONE: 'lib_st_done'}
_QUICK = (('all', 'lib_all'), ('today', 'lib_today'), ('7d', 'lib_7d'),
          ('unread', 'lib_unread'), ('flagged', 'lib_flagged'))


# ─────────────────────────────────────────────────────────────
#  Strings (merged into the viewer's translation table by the host)
# ─────────────────────────────────────────────────────────────
STRINGS = {
    'ko': {
        'lib_quick':          "빠른 보기",
        'lib_all':            "전체 스터디",
        'lib_today':          "오늘",
        'lib_7d':             "최근 7일",
        'lib_unread':         "미확인",
        'lib_flagged':        "★ 표시한 검사",
        'lib_folders':        "폴더",
        'lib_add_folder':     "+ 폴더 추가…",
        'lib_add_folder_title': "라이브러리에 추가할 폴더",
        'lib_more_tip':       "색인 관리",
        'lib_search_ph':      "이름, ID, 검사명, 메모, 태그 검색…  (Ctrl+F)",
        'lib_any_date':       "전체 기간",
        'lib_chip_7d':        "7일",
        'lib_chip_30d':       "30일",
        'lib_col_patient':    "환자",
        'lib_col_id':         "ID",
        'lib_col_sexage':     "성별/나이",
        'lib_col_date':       "검사일",
        'lib_col_mod':        "종류",
        'lib_col_desc':       "검사명",
        'lib_col_counts':     "시리즈 / 영상",
        'lib_col_memo':       "메모",
        'lib_col_loc':        "위치",
        'lib_status':         "상태",
        'lib_st_unread':      "미확인",
        'lib_st_active':      "진행 중",
        'lib_st_done':        "완료",
        'lib_star':           "★ 표시",
        'lib_tags':           "태그",
        'lib_tags_ph':        "쉼표로 구분 (예: HCC, LR-4)",
        'lib_memo':           "메모",
        'lib_memo_ph':        "이 검사에 대한 메모",
        'lib_location':       "위치",
        'lib_open':           "열기",
        'lib_reveal':         "탐색기에서 열기",
        'lib_rescan':         "다시 스캔",
        'lib_rescan_all':     "모든 폴더 다시 스캔",
        'lib_rename':         "이름 바꾸기…",
        'lib_rename_label':   "목록에 표시할 이름",
        'lib_remove':         "목록에서 제거",
        'lib_remove_confirm': "'{name}' 폴더를 목록에서 제거할까요?\n\n폴더와 DICOM 파일은 그대로 남습니다.",
        'lib_rebuild':        "색인 다시 만들기",
        'lib_export':         "라이브러리 내보내기…",
        'lib_import':         "라이브러리 가져오기…",
        'lib_export_title':   "라이브러리 파일을 저장할 폴더 (프로그램과 같은 폴더 권장)",
        'lib_export_overwrite': "이 폴더에 이미 라이브러리 파일이 있습니다. 덮어쓸까요?\n\n{path}",
        'lib_export_done':    "라이브러리를 내보냈습니다.\n\n{path}\n\n이 파일이 프로그램(HwangViewer.exe)과 같은 폴더에 있으면 시작할 때 이 파일을 라이브러리로 사용합니다. 폴더째 USB에 담아 다른 PC에서 실행해도 목록이 그대로 나옵니다.\n\nDICOM 폴더와 컬렉션 폴더는 복사되지 않습니다. 같은 USB에 함께 넣어 두면 드라이브 문자가 달라져도 자동으로 찾습니다.\n\n환자 이름과 ID가 들어 있는 파일입니다.",
        'lib_import_title':   "가져올 라이브러리 파일",
        'lib_msg_exported':   "라이브러리를 내보냈습니다: {path}",
        'lib_msg_export_failed': "라이브러리를 내보내지 못했습니다: {error}",
        'lib_msg_imported':   "라이브러리를 가져왔습니다  —  폴더 {n}개 추가, 상태·메모 {entries}건 반영",
        'lib_msg_import_failed': "라이브러리를 가져오지 못했습니다: {error}",
        'lib_msg_same_file':  "지금 사용 중인 라이브러리 파일입니다.",
        'lib_msg_portable_failed': "프로그램 옆의 라이브러리 파일을 열 수 없어 이 PC의 라이브러리를 사용합니다.",
        'lib_msg_switched':   "이제 프로그램 옆의 라이브러리 파일을 사용합니다: {path}",
        'lib_db_file':        "라이브러리 파일: {path}",
        'lib_wipe':           "라이브러리 데이터 모두 지우기…",
        'lib_wipe_confirm':   "폴더 목록, 색인, 상태·메모·태그, 익명화 컬렉션의 연결표, 썸네일을 이 PC에서 모두 지웁니다.\n되돌릴 수 없습니다.\n\nDICOM 파일은 지워지지 않습니다. 컬렉션 폴더도 그 안의 복사본·메모와 함께 디스크에 남습니다. 계속할까요?",
        'lib_offline':        "오프라인",
        'lib_scan_listing':   "파일 확인 중: {name}",
        'lib_scan_reading':   "색인 중: {name}  {done} / {total}",
        'lib_stop':           "중지",
        'lib_empty_title':    "등록된 폴더가 없습니다",
        'lib_empty_body':     "DICOM이 들어 있는 폴더를 추가하면 그 안의 검사가 목록으로 나타납니다.\n폴더와 파일은 옮기거나 바꾸지 않습니다. 폴더를 이 화면에 끌어다 놓아도 됩니다.",
        'lib_no_match':       "조건에 맞는 검사가 없습니다",
        'lib_indexing':       "색인 중입니다…",
        'lib_no_selection':   "검사를 선택하면 시리즈와 정보가 표시됩니다",
        'lib_n_selected':     "{n}개 검사 선택됨",
        'lib_n_images':       "{n}장",
        'lib_msg_added':      "폴더를 추가했습니다: {name}",
        'lib_msg_exists':     "이미 등록된 폴더입니다: {name}",
        'lib_msg_inside':     "이미 등록된 '{name}' 폴더 안에 있어 따로 추가하지 않았습니다.",
        'lib_msg_merged':     "안쪽에 등록돼 있던 폴더 {n}개를 '{name}'(으)로 합쳤습니다.",
        'lib_msg_offline':    "드라이브가 연결되어 있지 않아 열 수 없습니다: {name}",
        'lib_msg_open_many':  "한 번에 {n}개까지 엽니다. 나머지는 열지 않았습니다.",
        'lib_msg_scan_done':  "색인 완료: {name}  —  새 파일 {added}개, 없어진 파일 {removed}개",
        'lib_msg_root_offline': "폴더를 찾을 수 없습니다 (오프라인): {name}",
        'lib_status_hint':    "W: 뷰어로 전환  |  Enter·더블클릭: 열기  |  Esc: 검색 지우기",
        'lib_collections':    "컬렉션",
        'lib_cl_new':         "+ 새 컬렉션…",
        'lib_cl_title':       "새 컬렉션",
        'lib_cl_name':        "이름",
        'lib_cl_name_ph':     "예: HCC LI-RADS 증례",
        'lib_cl_where':       "저장 위치",
        'lib_cl_change':      "변경…",
        'lib_cl_create':      "만들기",
        'lib_cl_cancel':      "취소",
        'lib_cl_about':       "컬렉션에 넣은 검사는 이 위치의 새 폴더로 복사됩니다. 원본 폴더는 바뀌지 않습니다.",
        'lib_cl_moved':       "지난번에 쓴 저장 위치를 찾을 수 없어 기본 위치로 바꾸었습니다. 지난번 위치: {path}",
        'lib_cl_synced':      "클라우드와 동기화되는 폴더입니다. 환자 영상이 외부 서버로 올라갈 수 있으니 다른 위치를 고르세요.",
        'lib_cl_exists':      "이 위치에 같은 이름의 폴더가 이미 있습니다. 다른 이름을 쓰세요.",
        'lib_cl_bad_name':    "이 이름이나 위치로는 컬렉션을 만들 수 없습니다.",
        'lib_cl_failed':      "컬렉션을 만들지 못했습니다: {error}",
        'lib_cl_add_to':      "컬렉션에 추가",
        'lib_cl_add_new':     "새 컬렉션…",
        'lib_cl_empty':       "아직 검사가 없는 컬렉션입니다\n\n폴더의 검사를 이 컬렉션 이름 위로 끌어다 놓거나,\n검사를 오른쪽 클릭 → '컬렉션에 추가'를 고르세요",
        'lib_cl_take_out':    "이 컬렉션에서 빼기…",
        'lib_cl_take_out_confirm':"'{name}' 컬렉션에서 검사 {n}개를 뺄까요?\n\n컬렉션 안의 복사본은 휴지통으로 갑니다. 원본 폴더의 파일은 그대로입니다. 이 컬렉션에서 연 뷰어 탭은 닫힙니다.",
        'lib_cl_only_copy':   "이 중 검사 {n}개는 라이브러리의 다른 폴더에 없습니다. 원본이 이미 지워졌다면 이것이 마지막 사본입니다.",
        'lib_cl_delete':      "컬렉션 삭제…",
        'lib_cl_delete_confirm':"'{name}' 컬렉션(검사 {n}개)을 어떻게 할까요?\n\n{path}\n\n휴지통으로 보내기: 이 폴더와 안의 복사본을 휴지통으로 옮깁니다. 원본 폴더의 파일은 그대로입니다. 이 컬렉션에서 연 뷰어 탭은 닫힙니다.\n\n목록에서 제거: 폴더는 그대로 두고 목록에서만 뺍니다. '+ 폴더 추가…'로 다시 넣을 수 있습니다.",
        'lib_cl_to_trash':    "휴지통으로 보내기",
        'lib_cl_copying':     "복사 중: {name}  {done} / {total}",
        'lib_cl_msg_made':    "컬렉션을 만들었습니다: {name}",
        'lib_cl_msg_added':   "컬렉션을 목록에 추가했습니다: {name}",
        'lib_cl_msg_copied':  "'{name}' 컬렉션에 복사했습니다  —  새 파일 {new}개, 이미 있던 파일 {old}개",
        'lib_cl_msg_stopped': "'{name}' 컬렉션으로의 복사를 중지했습니다  —  {new}개 복사됨. 같은 검사를 다시 추가하면 이어서 복사합니다.",
        'lib_cl_msg_failed':  "'{name}' 컬렉션: 파일 {failed}개를 읽지 못해 복사하지 못했습니다 (새로 복사 {new}개).\n\n원본 드라이브를 확인하고 같은 검사를 다시 추가하면 빠진 파일만 복사합니다.",
        'lib_cl_msg_space':   "디스크 공간이 부족해 '{name}' 컬렉션에 다 복사하지 못했습니다.\n\n필요한 공간 {need}, 남은 공간 {free}",
        'lib_cl_msg_error':   "'{name}' 컬렉션 폴더에 쓸 수 없어 복사를 멈췄습니다: {error}",
        'lib_cl_msg_there':   "이미 이 컬렉션에 들어 있는 검사입니다.",
        'lib_cl_msg_trash_failed':"'{name}': 휴지통으로 보내지 못한 파일이 있습니다. 그 파일은 그대로 남아 있습니다.\n\n네트워크 드라이브나 USB처럼 휴지통이 없는 위치이거나, 파일이 사용 중일 수 있습니다. 탐색기에서 직접 지울 수 있습니다.",
        'lib_an_copies':      "복사본",
        'lib_an_plain':       "그대로",
        'lib_an_make':        "환자 정보 지우기 (익명화)",
        'lib_an_prefix':      "환자 번호",
        'lib_an_prefix_eg':   "이름과 등록번호 대신 {code}-001, {code}-002 …",
        'lib_an_prefix_bad':  "번호 앞에 붙일 영문자나 숫자를 입력하세요.",
        'lib_an_dates':       "검사 날짜",
        'lib_an_shift':       "환자마다 옮기기",
        'lib_an_remove':      "모두 지우기",
        'lib_an_shift_about': "환자마다 다른 일수만큼 옮깁니다. 검사 사이의 간격과 촬영 시각은 그대로입니다.",
        'lib_an_remove_about':"날짜와 시각을 모두 지웁니다. 시기별 촬영 간격이나 PET SUV를 계산할 수 없게 됩니다.",
        'lib_an_about':       "컬렉션에 넣은 검사는 이름, 등록번호, 병원, 의사 등 누구인지 알 수 있는 정보를 지운 새 파일로 복사됩니다. 원본은 바뀌지 않습니다.\n\n초음파는 영상 바깥의 글자를 지운 결과를 보여 드리고, 확인한 영상만 넣습니다. 그 밖에 글자가 찍혀 있을 수 있는 영상(캡처 화면, 선량 보고서 등)은 빼고 목록으로 알려 드립니다.\n\n어느 번호가 누구인지는 이 라이브러리에만 남고 컬렉션 폴더에는 들어가지 않습니다.",
        'lib_an_mark':        "[익명] {name}",
        'lib_an_from':        "익명화 사본 만들기…",
        'lib_an_from_name':   "{name} 익명",
        'lib_an_table':       "연결표 저장…",
        'lib_an_table_title': "연결표를 저장할 파일",
        'lib_an_table_name':  "{name} 연결표",
        'lib_an_table_head':  "번호|등록번호|이름|생년월일|검사일|사본의 검사일|검사명|Accession No.|원본 Study UID|사본 Study UID",
        'lib_an_table_done':  "연결표를 저장했습니다. 환자 이름과 등록번호가 들어 있으니 익명화한 폴더와 함께 보내지 마세요: {path}",
        'lib_tb_inside':     "익명화 컬렉션 폴더 안에는 저장할 수 없습니다. 이 파일에는 환자 이름과 등록번호가 있어서, 폴더를 건네면 함께 넘어갑니다. 다른 위치를 고르세요.",
        'lib_tb_synced':     "클라우드와 동기화되는 폴더입니다. 환자 이름과 등록번호가 외부 서버로 올라갈 수 있습니다. 그래도 저장할까요?",
        'lib_tb_open':       "파일을 저장하지 못했습니다. 이 파일이 Excel 같은 다른 프로그램에 열려 있으면 닫고 다시 저장하세요. 열려 있지 않으면 저장할 수 있는 다른 위치를 고르세요.",
        'lib_tb_failed':     "파일을 저장하지 못했습니다: {error}",
        'lib_cl_list':       "검사 목록 저장…",
        'lib_cl_list_title': "검사 목록을 저장할 파일",
        'lib_cl_list_name':  "{name} 목록",
        'lib_cl_list_head':  "환자|ID|성별|나이|검사일|종류|검사명|Accession No.|시리즈|영상",
        'lib_cl_list_done':  "검사 목록을 저장했습니다: {path}",
        'lib_cl_list_names': "검사 목록을 저장했습니다. 환자 이름과 ID가 들어 있습니다: {path}",
        'lib_an_nokey':       "'{name}'은(는) 다른 라이브러리에서 만든 익명화 컬렉션입니다. 여기에는 연결표가 없어서, 검사를 추가하면 같은 환자가 다른 번호를 받을 수 있습니다.\n\n컬렉션을 만든 PC에서 '⋯ → 라이브러리 내보내기…'로 저장한 파일을 '⋯ → 라이브러리 가져오기…'로 가져오면 추가할 수 있습니다.",
        'lib_an_left_title':  "넣지 않은 영상",
        'lib_an_left':        "'{name}' 컬렉션에 새로 넣은 영상은 {new}장입니다. 아래 {n}장은 넣지 않았습니다.",
        'lib_an_failed':      "파일 {failed}개는 읽지 못했거나, 환자 정보가 다 지워졌는지 확인되지 않아 넣지 않았습니다.",
        'lib_an_look':        "사본을 건네기 전에 영상을 한 번 넘겨 보세요. 영상 안에 찍힌 글자는 프로그램이 읽지 못합니다.",
        'lib_an_left_head':   "검사|시리즈|영상|이유",
        'lib_an_r_marked':    "글자가 찍혀 있다고 표시된 영상",
        'lib_an_r_capture':   "캡처 화면이나 보고서",
        'lib_an_r_kind':      "글자가 찍혀 나오는 종류의 영상",
        'lib_an_r_colour':    "컬러 영상 (글자나 색 막대가 있을 수 있음)",
        'lib_an_r_overlay':   "픽셀 안에 그림이 겹쳐 있음",
        'lib_an_r_no_image':  "영상이 아닌 자료 (리포트, 구조 등)",
        'lib_an_r_regions':   "초음파: 영상의 위치를 알 수 없음",
        'lib_an_r_refused':   "확인 화면에서 뺐거나 보지 않은 초음파 영상",
        'lib_rv_title':      "초음파 영상 확인",
        'lib_rv_about':      "영상 바깥은 모두 검게 지웠습니다. 이름, 번호, 날짜가 남아 있지 않은지 한 장씩 봐 주세요. 남은 글자는 마우스로 끌어 지우거나 그 영상을 빼면 됩니다. 화면에 한 번 나온 영상만 넣습니다.",
        'lib_rv_image':      "영상 {n}",
        'lib_rv_clip':       "영상 {n}  (클립, {frames}장)",
        'lib_rv_play':       "재생 / 정지 (S)",
        'lib_rv_refuse':     "이 영상 빼기 (X)",
        'lib_rv_take':       "다시 넣기 (X)",
        'lib_rv_undo':       "지운 곳 되돌리기 (Ctrl+Z)",
        'lib_rv_everywhere': "모든 영상에서 같은 곳 지우기",
        'lib_rv_everywhere_tip': "여기서 끌어 지운 곳을 크기가 같은 다른 영상에서도 지웁니다.",
        'lib_rv_count':      "전체 {all}장 · 넣기 {going} · 아직 안 봄 {unseen} · 빼기 {refused}",
        'lib_rv_ok':         "확인한 {n}장 넣기",
        'lib_rv_cancel':     "넣지 않기",
        'lib_rv_loading':    "읽는 중…",
        'lib_rv_broken':     "읽을 수 없는 영상입니다. 넣지 않습니다.",
        'lib_rv_careful':    "파일에 화면 전체가 영상이라고 적혀 있어서 지운 곳이 거의 없습니다. 이름이 그대로 있을 수 있으니 잘 봐 주세요.",
        'lib_rv_really':     "확인한 영상 {n}장을 넣지 않고 닫을까요?",
        'lib_an_carry':       "원본 컬렉션에 적은 내용도 사본에 함께 넣습니다 (대상자 번호, 태그, 메모는 제외). 이름, 번호, 날짜가 든 칸은 옮기지 않고 목록으로 알려 드립니다.",
        'lib_an_carried':     "적어 둔 내용도 옮겼습니다 (검사 {n}개)",
        'lib_an_kept_title':  "옮기지 않은 내용",
        'lib_an_kept':        "아래 {n}칸은 환자가 누구인지 알 수 있는 글자가 있어서 '{name}' 컬렉션으로 옮기지 않았습니다. 필요하면 그 부분을 빼고 사본에 직접 적어 주세요. 원본 컬렉션의 내용은 그대로 있습니다.",
        'lib_an_kept_head':   "번호|검사|칸|걸린 글자",
        'lib_an_kept_unread': "(원본 파일을 읽지 못해 확인하지 못함)",
        'lib_an_look_text':   "사본을 건네기 전에 옮긴 내용도 한 번 읽어 보세요. 별명, 직업, 사는 곳, 다른 사람이나 다른 병원의 이름, 영상 정보와 다르게 적은 이름은 프로그램이 알아보지 못합니다.",
        'lib_cl_purpose':    "용도",
        'lib_pp_general':    "일반",
        'lib_pp_research':   "연구",
        'lib_pp_teaching':   "교육",
        'lib_pp_general_about':"검사마다 상태, 태그, 메모를 적습니다. 용도는 나중에 바꿀 수 있습니다.",
        'lib_pp_research_about':"검사마다 대상자 번호, 군, 시점, 포함 여부와 제외 사유도 적습니다. 용도는 나중에 바꿀 수 있습니다.",
        'lib_pp_teaching_about':"검사마다 제목, 병력, 소견, 진단, 감별진단, 토의, 난이도, 분과도 적습니다. 용도는 나중에 바꿀 수 있습니다.",
        'lib_f_head_research':"연구 정보",
        'lib_f_head_teaching':"증례 정보",
        'lib_f_subject':     "대상자 번호",
        'lib_f_group':       "군",
        'lib_f_timepoint':   "시점",
        'lib_f_decision':    "포함 여부",
        'lib_f_reason':      "제외 사유",
        'lib_f_title':       "제목",
        'lib_f_history':     "병력",
        'lib_f_findings':    "소견",
        'lib_f_diagnosis':   "진단",
        'lib_f_differential':"감별진단",
        'lib_f_discussion':  "토의",
        'lib_f_level':       "난이도",
        'lib_f_category':    "분과",
        'lib_fp_subject':    "예: S-001",
        'lib_fp_group':      "예: 치료군",
        'lib_fp_timepoint':  "예: 치료 전, 3개월",
        'lib_fp_reason':     "예: 움직임 인공물",
        'lib_fp_title':      "예: 우연히 발견된 간 종괴",
        'lib_v_include':     "포함",
        'lib_v_exclude':     "제외",
        'lib_v_primary':     "초급",
        'lib_v_intermediate':"중급",
        'lib_v_advanced':    "고급",
        'lib_v_neuro':       "신경·두경부",
        'lib_v_chest':       "흉부",
        'lib_v_cardiovascular':"심장혈관",
        'lib_v_breast':      "유방",
        'lib_v_gastrointestinal':"소화기",
        'lib_v_genitourinary':"비뇨생식기",
        'lib_v_musculoskeletal':"근골격",
        'lib_v_pediatric':   "소아",
        'lib_v_interventional':"인터벤션",
        'lib_v_ultrasound':  "초음파",
        'lib_v_nuclear':     "핵의학",
        'lib_v_other':       "기타",
        'lib_f_mixed':       "(서로 다름)",
        'lib_f_private':     "여기에 적은 내용과 태그, 메모는 컬렉션 폴더에 저장되어 사본과 함께 전달됩니다. 환자 이름이나 등록번호를 적지 마세요.",
        'lib_q_hide':        "진단 가리기",
        'lib_q_tip':         "제목, 소견, 진단, 감별진단, 토의, 검사명, 태그, 메모를 목록과 뷰어에서 가립니다. 가린 내용은 검색에도 나오지 않습니다. 컬렉션 이름과 시리즈 이름은 그대로 보이고, '전체 스터디' 같은 다른 보기에서는 가리지 않습니다.",
        'lib_q_show':        "답 보기",
        'lib_q_cover':       "답 가리기",
        'lib_cl_unwritten':  "검사 {n}개에 적은 내용을 아직 컬렉션 폴더에 저장하지 못했습니다. 드라이브가 연결되지 않았거나 쓸 수 없는 상태입니다. 지금 진행하면 그 내용은 사라집니다.",
        'lib_sf_head':       "저장된 필터",
        'lib_sf_save':       "필터 저장",
        'lib_sf_tip':        "지금 검색어와 필터를 저장해 왼쪽 목록에 두기",
        'lib_sf_name':       "왼쪽 목록에 표시할 이름",
        'lib_sf_there':      "'{name}' 필터가 이미 있습니다. 지금 조건으로 바꿀까요?",
        'lib_sf_taken':      "이 이름의 필터가 이미 있습니다. 다른 이름을 쓰세요.",
        'lib_sf_delete':     "필터 삭제",
        'lib_sf_msg':        "필터를 저장했습니다: {name}",
        'lib_ex_menu':       "검사 내보내기…",
        'lib_ex_series':     "이 시리즈만 내보내기…",
        'lib_ex_title':      "검사 내보내기",
        'lib_ex_what':       "내용",
        'lib_ex_total':      "검사 {studies}개, 시리즈 {series}개, 영상 {images}장 ({size})",
        'lib_ex_kind':       "형식",
        'lib_ex_dicom':      "DICOM (DICOMDIR)",
        'lib_ex_nifti':      "NIfTI (.nii.gz)",
        'lib_ex_dicom_about': "CD나 USB로 다른 병원에 보낼 때 쓰는 형식입니다. 파일을 규격에 맞는 폴더로 정리하고 목록(DICOMDIR)을 만들어, 받는 쪽 PACS나 뷰어에서 폴더째 읽을 수 있습니다.",
        'lib_ex_nifti_about': "3D Slicer, ITK-SNAP, Python 같은 분석 프로그램에서 쓰는 형식입니다. 시리즈를 볼륨 파일로 바꾸고 촬영 조건을 표(series.csv)로 함께 저장합니다. 슬라이스 간격이 일정하지 않은 시리즈처럼 위치가 정확하지 않게 될 것은 빼고 알려 드립니다.",
        'lib_ex_dicom_names': "환자 이름과 등록번호가 그대로 들어갑니다. 연구나 교육에 쓸 것이면 익명화 사본을 내보내세요.",
        'lib_ex_nifti_names': "파일 안에는 환자 이름이 들어가지 않지만, 폴더 이름에 대상자 번호나 환자 ID가 들어갑니다. 환자 ID를 감추려면 익명화 사본을 내보내세요.",
        'lib_ex_only':       "시리즈",
        'lib_ex_only_ph':    "시리즈 이름에 든 말 (쉼표로 여러 개, 비우면 전부)",
        'lib_ex_folder':     "폴더 이름",
        'lib_ex_folder_ph':  "비우면 저장 위치에 바로 (USB 맨 위에 둘 때)",
        'lib_ex_go':         "내보내기",
        'lib_ex_missing':    "고른 검사 중 {n}개는 드라이브가 연결되어 있지 않아 빠집니다.",
        'lib_ex_none':       "이 말이 이름에 든 시리즈가 없습니다.",
        'lib_ex_taken':      "그 폴더에 이미 다른 파일이 있습니다. 다른 이름을 쓰세요.",
        'lib_ex_inside':     "컬렉션 폴더 안으로는 내보낼 수 없습니다. 다른 위치를 고르세요.",
        'lib_ex_gone':       "저장 위치를 찾을 수 없습니다. 다른 위치를 고르세요.",
        'lib_ex_working':    "내보내는 중: 영상 {done} / {total}",
        'lib_ex_done_dicom': "영상 {n}장을 내보냈습니다: {path}",
        'lib_ex_done_nifti': "NIfTI 파일 {n}개를 만들었습니다: {path}",
        'lib_ex_stopped':    "내보내기를 중지했습니다.",
        'lib_ex_remains':    "다른 프로그램이 파일을 잡고 있어, 만들다 만 것을 다 지우지 못했습니다. 환자의 영상이 들어 있으니 직접 지워 주세요.\n{path}",
        'lib_ex_died':       "지난번에 검사를 내보내다 프로그램이 끝나, 만들다 만 것이 남아 있습니다. 환자의 영상이 들어 있으니 확인하고 지워 주세요.\n{path}",
        'lib_ex_stopped_dicom': "내보내기를 중지했습니다. 만들던 폴더는 지웠습니다.",
        'lib_ex_stopped_nifti': "내보내기를 중지했습니다. 그때까지 만든 파일 {n}개는 남아 있습니다: {path}",
        'lib_ex_space':      "디스크 공간이 부족해 내보내기를 마치지 못했습니다.\n\n필요한 공간 {need}, 남은 공간 {free}",
        'lib_ex_error':      "저장 위치에 쓸 수 없어 내보내기를 멈췄습니다: {error}",
        'lib_ex_failed':     "파일 {failed}개는 읽지 못해 빠졌습니다. 원본 드라이브를 확인하세요.",
        'lib_ex_nothing':    "내보낼 수 있는 영상이 없습니다.",
        'lib_ex_quit':       "검사를 내보내는 중입니다. 지금 끄면 내보내기가 중지됩니다. 그래도 끌까요?",
        'lib_ex_left_title': "내보내지 않은 영상",
        'lib_ex_left':       "아래 영상 {n}장은 내보내지 않았습니다.",
        'lib_ex_look_dicom': "DICOMDIR에는 규격에 맞는 파일만 넣을 수 있습니다.",
        'lib_ex_look_nifti': "빠진 시리즈와 이유는 series.csv에도 적혀 있습니다.",
        'lib_ex_r_unreadable': "영상을 읽지 못함",
        'lib_ex_r_noimage':  "영상이 아닌 자료 (리포트, 구조 등)",
        'lib_ex_r_color':    "컬러 영상",
        'lib_ex_r_position': "위치 정보가 없음 (X선, 초음파, 캡처 등)",
        'lib_ex_r_localizer': "위치 잡이 영상 (localizer)",
        'lib_ex_r_mosaic':   "여러 슬라이스를 한 장에 모은 영상 (mosaic)",
        'lib_ex_r_single':   "한 장뿐이라 볼륨이 되지 않음",
        'lib_ex_r_incomplete': "위치마다 영상 수가 다름",
        'lib_ex_r_gaps':     "슬라이스 간격이 일정하지 않음",
        'lib_ex_r_tilt':     "갠트리가 기울어진 CT",
        'lib_ex_r_nouid':    "검사·시리즈·영상의 고유 번호(UID)가 없음",
        'lib_ex_r_private':  "제조사 전용 형식",
    },
    'en': {
        'lib_quick':          "Quick views",
        'lib_all':            "All studies",
        'lib_today':          "Today",
        'lib_7d':             "Last 7 days",
        'lib_unread':         "Unread",
        'lib_flagged':        "★ Starred",
        'lib_folders':        "Folders",
        'lib_add_folder':     "+ Add folder…",
        'lib_add_folder_title': "Folder to add to the library",
        'lib_more_tip':       "Manage the index",
        'lib_search_ph':      "Search name, ID, description, memo, tags…  (Ctrl+F)",
        'lib_any_date':       "Any date",
        'lib_chip_7d':        "7 days",
        'lib_chip_30d':       "30 days",
        'lib_col_patient':    "Patient",
        'lib_col_id':         "ID",
        'lib_col_sexage':     "Sex/Age",
        'lib_col_date':       "Study date",
        'lib_col_mod':        "Mod.",
        'lib_col_desc':       "Description",
        'lib_col_counts':     "Series / Images",
        'lib_col_memo':       "Memo",
        'lib_col_loc':        "Location",
        'lib_status':         "Status",
        'lib_st_unread':      "Unread",
        'lib_st_active':      "In progress",
        'lib_st_done':        "Done",
        'lib_star':           "★ Star",
        'lib_tags':           "Tags",
        'lib_tags_ph':        "Comma-separated (e.g. HCC, LR-4)",
        'lib_memo':           "Memo",
        'lib_memo_ph':        "Notes on this study",
        'lib_location':       "Location",
        'lib_open':           "Open",
        'lib_reveal':         "Show in Explorer",
        'lib_rescan':         "Rescan",
        'lib_rescan_all':     "Rescan all folders",
        'lib_rename':         "Rename…",
        'lib_rename_label':   "Name shown in the list",
        'lib_remove':         "Remove from list",
        'lib_remove_confirm': "Remove the folder '{name}' from the list?\n\nThe folder and its DICOM files stay where they are.",
        'lib_rebuild':        "Rebuild index",
        'lib_export':         "Export library…",
        'lib_import':         "Import library…",
        'lib_export_title':   "Folder for the library file (next to the program is best)",
        'lib_export_overwrite': "This folder already has a library file. Replace it?\n\n{path}",
        'lib_export_done':    "The library was exported.\n\n{path}\n\nWhen this file is in the same folder as the program (HwangViewer.exe), the program uses it as its library at start-up. Copy the folder to a USB drive and the list is there on another PC too.\n\nDICOM folders and collection folders are not copied. Put them on the same USB drive and they are found even when the drive letter changes.\n\nThe file contains patient names and IDs.",
        'lib_import_title':   "Library file to import",
        'lib_msg_exported':   "Library exported: {path}",
        'lib_msg_export_failed': "The library could not be exported: {error}",
        'lib_msg_imported':   "Library imported  —  {n} folder(s) added, {entries} status/memo entries merged",
        'lib_msg_import_failed': "The library could not be imported: {error}",
        'lib_msg_same_file':  "That is the library file in use.",
        'lib_msg_portable_failed': "The library file next to the program could not be opened; this PC's own library is in use.",
        'lib_msg_switched':   "Now using the library file next to the program: {path}",
        'lib_db_file':        "Library file: {path}",
        'lib_wipe':           "Erase all library data…",
        'lib_wipe_confirm':   "This erases the folder list, the index, every status, memo and tag, the linking tables of de-identified collections, and the thumbnails from this PC.\nIt cannot be undone.\n\nDICOM files are not deleted. Collection folders stay on disk too, with their copies and memos. Continue?",
        'lib_offline':        "Offline",
        'lib_scan_listing':   "Checking files: {name}",
        'lib_scan_reading':   "Indexing: {name}  {done} / {total}",
        'lib_stop':           "Stop",
        'lib_empty_title':    "No folders yet",
        'lib_empty_body':     "Add a folder that holds DICOM files and its studies are listed here.\nThe folder and files are never moved or changed. You can also drop a folder onto this page.",
        'lib_no_match':       "No studies match",
        'lib_indexing':       "Indexing…",
        'lib_no_selection':   "Select a study to see its series and details",
        'lib_n_selected':     "{n} studies selected",
        'lib_n_images':       "{n} images",
        'lib_msg_added':      "Folder added: {name}",
        'lib_msg_exists':     "Folder is already in the list: {name}",
        'lib_msg_inside':     "Not added: it is inside the folder '{name}', which is already in the list.",
        'lib_msg_merged':     "{n} folder(s) inside it were merged into '{name}'.",
        'lib_msg_offline':    "Cannot open: the drive is not connected ({name})",
        'lib_msg_open_many':  "Opened {n} studies; the rest of the selection was left closed.",
        'lib_msg_scan_done':  "Indexed {name}  —  {added} new files, {removed} gone",
        'lib_msg_root_offline': "Folder not found (offline): {name}",
        'lib_status_hint':    "W: switch to the viewer  |  Enter / double-click: open  |  Esc: clear search",
        'lib_collections':    "Collections",
        'lib_cl_new':         "+ New collection…",
        'lib_cl_title':       "New collection",
        'lib_cl_name':        "Name",
        'lib_cl_name_ph':     "e.g. HCC LI-RADS cases",
        'lib_cl_where':       "Kept in",
        'lib_cl_change':      "Change…",
        'lib_cl_create':      "Create",
        'lib_cl_cancel':      "Cancel",
        'lib_cl_about':       "Studies added to the collection are copied into a new folder here. The original folders are not changed.",
        'lib_cl_moved':       "The place used last time cannot be found, so this is the default one. Last time: {path}",
        'lib_cl_synced':      "This folder is synced with a cloud service. Patient images could be uploaded to an outside server; choose another place.",
        'lib_cl_exists':      "There is already a folder with this name here. Use another name.",
        'lib_cl_bad_name':    "A collection cannot be made with this name or in this place.",
        'lib_cl_failed':      "The collection could not be created: {error}",
        'lib_cl_add_to':      "Add to collection",
        'lib_cl_add_new':     "New collection…",
        'lib_cl_empty':       "No studies in this collection yet\n\nDrag studies from a folder onto the collection's name,\nor right-click a study → 'Add to collection'",
        'lib_cl_take_out':    "Take out of this collection…",
        'lib_cl_take_out_confirm':"Take {n} study(ies) out of the collection '{name}'?\n\nThe copies in the collection go to the recycle bin. The files in the original folders stay where they are. Viewer tabs opened from this collection are closed.",
        'lib_cl_only_copy':   "{n} of them are in no other folder of the library. If the originals have been deleted, this is the last copy.",
        'lib_cl_delete':      "Delete collection…",
        'lib_cl_delete_confirm':"What should happen to the collection '{name}' ({n} studies)?\n\n{path}\n\nMove to recycle bin: this folder and the copies in it go to the recycle bin. The files in the original folders stay where they are. Viewer tabs opened from this collection are closed.\n\nRemove from list: the folder stays and is only taken off the list. '+ Add folder…' brings it back.",
        'lib_cl_to_trash':    "Move to recycle bin",
        'lib_cl_copying':     "Copying: {name}  {done} / {total}",
        'lib_cl_msg_made':    "Collection created: {name}",
        'lib_cl_msg_added':   "Collection added to the list: {name}",
        'lib_cl_msg_copied':  "Copied to '{name}'  —  {new} new files, {old} already there",
        'lib_cl_msg_stopped': "Copying to '{name}' was stopped  —  {new} files copied. Add the same studies again to go on.",
        'lib_cl_msg_failed':  "Collection '{name}': {failed} file(s) could not be read and were not copied ({new} new files copied).\n\nCheck the drive with the originals and add the same studies again; only what is missing is copied.",
        'lib_cl_msg_space':   "There is not enough disk space to copy everything to '{name}'.\n\nNeeded {need}, free {free}",
        'lib_cl_msg_error':   "Copying stopped: the folder of '{name}' cannot be written to ({error})",
        'lib_cl_msg_there':   "Already in this collection.",
        'lib_cl_msg_trash_failed':"'{name}': some files could not be moved to the recycle bin. They are still there.\n\nThe place may have no recycle bin (network drive, USB drive), or a file is in use. You can delete them in Explorer.",
        'lib_an_copies':      "Copies",
        'lib_an_plain':       "As they are",
        'lib_an_make':        "No patient information (de-identified)",
        'lib_an_prefix':      "Patient number",
        'lib_an_prefix_eg':   "{code}-001, {code}-002 … in place of name and ID",
        'lib_an_prefix_bad':  "Enter letters or digits to go before the number.",
        'lib_an_dates':       "Study dates",
        'lib_an_shift':       "Move, per patient",
        'lib_an_remove':      "Remove",
        'lib_an_shift_about': "Each patient's dates move by a different number of days. The intervals between studies and the times of day stay.",
        'lib_an_remove_about':"All dates and times go. The timing of dynamic phases and PET SUV can then no longer be worked out.",
        'lib_an_about':       "Studies added to the collection are copied into new files without the name, ID, hospital, physicians and whatever else tells who it is. The originals are not changed.\n\nUltrasound images are shown to you with everything around the image erased; those you have looked at go in. Others that may have text burned in (screen captures, dose reports) are left out, and you get a list of them.\n\nWhich number is which patient stays in this library only, not in the collection's folder.",
        'lib_an_mark':        "[De-ID] {name}",
        'lib_an_from':        "Make a de-identified copy…",
        'lib_an_from_name':   "{name} de-identified",
        'lib_an_table':       "Save linking table…",
        'lib_an_table_title': "File for the linking table",
        'lib_an_table_name':  "{name} linking table",
        'lib_an_table_head':  "Number|Patient ID|Name|Birth date|Study date|Study date in the copy|Description|Accession No.|Original Study UID|Study UID in the copy",
        'lib_an_table_done':  "Linking table saved. It holds names and patient IDs; do not send it along with the de-identified folder: {path}",
        'lib_tb_inside':     "This file cannot be saved inside a de-identified collection. It holds patient names and IDs, and whoever gets the folder would get them too. Choose another place.",
        'lib_tb_synced':     "This folder is synced with a cloud service. Patient names and IDs could be uploaded to an outside server. Save it anyway?",
        'lib_tb_open':       "The file could not be saved. If it is open in Excel or another program, close it there and save again. If it is not, choose a place you can write to.",
        'lib_tb_failed':     "The file could not be saved: {error}",
        'lib_cl_list':       "Save list of studies…",
        'lib_cl_list_title': "File for the list of studies",
        'lib_cl_list_name':  "{name} studies",
        'lib_cl_list_head':  "Patient|ID|Sex|Age|Date|Modality|Description|Accession No.|Series|Images",
        'lib_cl_list_done':  "List of studies saved: {path}",
        'lib_cl_list_names': "List of studies saved. It holds patient names and IDs: {path}",
        'lib_an_nokey':       "'{name}' is a de-identified collection made in another library. Its linking table is not here, so a patient could get a second number if studies were added.\n\nOn the PC it was made on, use '⋯ → Export library…', then '⋯ → Import library…' here with that file.",
        'lib_an_left_title':  "Images left out",
        'lib_an_left':        "{new} new image(s) went into the collection '{name}'. These {n} did not:",
        'lib_an_failed':      "{failed} file(s) were left out because they could not be read, or because it was not certain that all patient information was gone.",
        'lib_an_look':        "Page through the images before you pass the copies on. Text inside a picture is not something the program can read.",
        'lib_an_left_head':   "Study|Series|Images|Reason",
        'lib_an_r_marked':    "Marked as having text burned in",
        'lib_an_r_capture':   "Screen capture or report",
        'lib_an_r_kind':      "A kind of image that usually has text in it",
        'lib_an_r_colour':    "Colour image (may have text or a colour bar)",
        'lib_an_r_overlay':   "Has graphics hidden in the pixels",
        'lib_an_r_no_image':  "Not an image (report, structures, …)",
        'lib_an_r_regions':   "Ultrasound: position of the image unknown",
        'lib_an_r_refused':   "Ultrasound image that you took out or did not look at",
        'lib_rv_title':      "Look at the ultrasound images",
        'lib_rv_about':      "Everything around the image has been blackened. Look at each one: is there a name, a number or a date left? Drag over text to erase it, or take the image out. Only images that have been on the screen go in.",
        'lib_rv_image':      "Image {n}",
        'lib_rv_clip':       "Image {n}  (clip, {frames} frames)",
        'lib_rv_play':       "Play / stop (S)",
        'lib_rv_refuse':     "Take this image out (X)",
        'lib_rv_take':       "Put it back in (X)",
        'lib_rv_undo':       "Undo erasing (Ctrl+Z)",
        'lib_rv_everywhere': "Erase the same places in all images",
        'lib_rv_everywhere_tip': "Erases what you dragged over here in all other images of the same size as well.",
        'lib_rv_count':      "{all} in all · {going} go in · {unseen} not looked at yet · {refused} taken out",
        'lib_rv_ok':         "Add the {n} you looked at",
        'lib_rv_cancel':     "Add none",
        'lib_rv_loading':    "Reading…",
        'lib_rv_broken':     "This image cannot be read. It does not go in.",
        'lib_rv_careful':    "According to the file the whole screen is the image, so hardly anything was erased. Look carefully: the name may still be there.",
        'lib_rv_really':     "Close without adding the {n} images you looked at?",
        'lib_an_carry':       "What was entered in the original collection goes into the copies too, except subject numbers, tags and memos. Fields with a name, a number or a date in them stay behind and are listed.",
        'lib_an_carried':     "with what was entered for {n} of the studies",
        'lib_an_kept_title':  "Text not carried over",
        'lib_an_kept':        "{n} field(s) did not go into '{name}' because something in them may tell who the patient is. Enter them in the copy without it if you need them. The original collection still has them.",
        'lib_an_kept_head':   "Number|Study|Field|Found",
        'lib_an_kept_unread': "(could not be checked: the original files cannot be read)",
        'lib_an_look_text':   "Read the texts that were carried over, too, before you pass the copies on. The program does not recognise nicknames, occupations, places, names of other people and hospitals, or a name spelled differently from the one in the images.",
        'lib_cl_purpose':    "Purpose",
        'lib_pp_general':    "General",
        'lib_pp_research':   "Research",
        'lib_pp_teaching':   "Teaching",
        'lib_pp_general_about':"Status, tags and a memo for each study. The purpose can be changed later.",
        'lib_pp_research_about':"Also a subject number, group, timepoint, and whether it is included or why not, for each study. The purpose can be changed later.",
        'lib_pp_teaching_about':"Also a title, history, findings, diagnosis, differential, discussion, level and category for each study. The purpose can be changed later.",
        'lib_f_head_research':"Research",
        'lib_f_head_teaching':"Case",
        'lib_f_subject':     "Subject no.",
        'lib_f_group':       "Group",
        'lib_f_timepoint':   "Timepoint",
        'lib_f_decision':    "Inclusion",
        'lib_f_reason':      "Reason",
        'lib_f_title':       "Title",
        'lib_f_history':     "History",
        'lib_f_findings':    "Findings",
        'lib_f_diagnosis':   "Diagnosis",
        'lib_f_differential':"Differential",
        'lib_f_discussion':  "Discussion",
        'lib_f_level':       "Level",
        'lib_f_category':    "Category",
        'lib_fp_subject':    "e.g. S-001",
        'lib_fp_group':      "e.g. Treatment",
        'lib_fp_timepoint':  "e.g. Baseline, 3 months",
        'lib_fp_reason':     "e.g. Motion artifact",
        'lib_fp_title':      "e.g. Incidental liver mass",
        'lib_v_include':     "Included",
        'lib_v_exclude':     "Excluded",
        'lib_v_primary':     "Basic",
        'lib_v_intermediate':"Intermediate",
        'lib_v_advanced':    "Advanced",
        'lib_v_neuro':       "Neuro, head and neck",
        'lib_v_chest':       "Chest",
        'lib_v_cardiovascular':"Cardiovascular",
        'lib_v_breast':      "Breast",
        'lib_v_gastrointestinal':"Gastrointestinal",
        'lib_v_genitourinary':"Genitourinary",
        'lib_v_musculoskeletal':"Musculoskeletal",
        'lib_v_pediatric':   "Pediatric",
        'lib_v_interventional':"Interventional",
        'lib_v_ultrasound':  "Ultrasound",
        'lib_v_nuclear':     "Nuclear medicine",
        'lib_v_other':       "Other",
        'lib_f_mixed':       "(different)",
        'lib_f_private':     "What is entered here, and the tags and memo, is stored in the collection's folder and goes along with the copies. Do not enter patient names or IDs.",
        'lib_q_hide':        "Hide diagnosis",
        'lib_q_tip':         "Hides title, findings, diagnosis, differential, discussion, study description, tags and memo in the list and in the viewer. A search does not find them either. The names of the collection and of the series stay visible, and nothing is hidden in other views such as 'All studies'.",
        'lib_q_show':        "Show answer",
        'lib_q_cover':       "Hide answer",
        'lib_cl_unwritten':  "What was entered for {n} of its studies has not been saved in the collection's folder: the drive is not connected, or cannot be written to. If you go on now, it is lost.",
        'lib_sf_head':       "Saved filters",
        'lib_sf_save':       "Save filter",
        'lib_sf_tip':        "Keep this search and these filters in the list on the left",
        'lib_sf_name':       "Name shown in the list on the left",
        'lib_sf_there':      "There is a filter '{name}' already. Replace it with what is set now?",
        'lib_sf_taken':      "There is a filter with this name already. Choose another one.",
        'lib_sf_delete':     "Delete filter",
        'lib_sf_msg':        "Filter saved: {name}",
        'lib_ex_menu':       "Export studies…",
        'lib_ex_series':     "Export this series only…",
        'lib_ex_title':      "Export studies",
        'lib_ex_what':       "Contents",
        'lib_ex_total':      "Studies: {studies}, series: {series}, images: {images} ({size})",
        'lib_ex_kind':       "Format",
        'lib_ex_dicom':      "DICOM (DICOMDIR)",
        'lib_ex_nifti':      "NIfTI (.nii.gz)",
        'lib_ex_dicom_about': "For another hospital, on a CD or USB stick. The files are arranged in standard folders with a directory (DICOMDIR), so that a PACS or a viewer can read the folder as a whole.",
        'lib_ex_nifti_about': "For analysis programs such as 3D Slicer, ITK-SNAP or Python. Series become volume files, with the scan parameters in a table (series.csv). Series whose geometry would come out wrong, such as those with uneven slice spacing, are left out and listed.",
        'lib_ex_dicom_names': "Patient names and IDs are in the files as they are. For research or teaching, export a de-identified copy instead.",
        'lib_ex_nifti_names': "The files do not hold patient names, but the folders are named after the subject number or the patient ID. To keep IDs out, export a de-identified copy instead.",
        'lib_ex_only':       "Series",
        'lib_ex_only_ph':    "Words in the series name (separate with commas; empty = all)",
        'lib_ex_folder':     "Folder name",
        'lib_ex_folder_ph':  "Empty: directly in that place (the top of a USB stick)",
        'lib_ex_go':         "Export",
        'lib_ex_missing':    "Selected studies left out because their drive is not connected: {n}",
        'lib_ex_none':       "No series has this in its name.",
        'lib_ex_taken':      "That folder already holds other files. Choose another name.",
        'lib_ex_inside':     "Studies cannot be exported into the folder of a collection. Choose another place.",
        'lib_ex_gone':       "That place cannot be found. Choose another one.",
        'lib_ex_working':    "Exporting: {done} / {total} images",
        'lib_ex_done_dicom': "{n} image(s) exported: {path}",
        'lib_ex_done_nifti': "{n} NIfTI file(s) made: {path}",
        'lib_ex_stopped':    "The export was stopped.",
        'lib_ex_remains':    "Unfinished files could not all be deleted: another program is using them. They hold patient images, so please delete them yourself.\n{path}",
        'lib_ex_died':       "The program ended last time while studies were being exported, and unfinished files are still there. They hold patient images, so please check and delete them.\n{path}",
        'lib_ex_stopped_dicom': "The export was stopped. The unfinished folder was deleted.",
        'lib_ex_stopped_nifti': "The export was stopped. What was made so far, {n} file(s), is still there: {path}",
        'lib_ex_space':      "There is not enough disk space to finish the export.\n\nNeeded {need}, free {free}",
        'lib_ex_error':      "The export stopped: that place cannot be written to ({error})",
        'lib_ex_failed':     "{failed} file(s) could not be read and are missing. Check the drive they are on.",
        'lib_ex_nothing':    "There was no image that could be exported.",
        'lib_ex_quit':       "Studies are being exported. Closing the program now stops that. Close it anyway?",
        'lib_ex_left_title': "Images not exported",
        'lib_ex_left':       "These {n} image(s) were not exported:",
        'lib_ex_look_dicom': "A DICOMDIR can only list files that follow the standard.",
        'lib_ex_look_nifti': "What was left out, and why, is in series.csv as well.",
        'lib_ex_r_unreadable': "Image could not be read",
        'lib_ex_r_noimage':  "Not an image (report, structure set…)",
        'lib_ex_r_color':    "Color image",
        'lib_ex_r_position': "No position (radiograph, ultrasound, screenshot…)",
        'lib_ex_r_localizer': "Localizer",
        'lib_ex_r_mosaic':   "Many slices in one image (mosaic)",
        'lib_ex_r_single':   "Only one image: not a volume",
        'lib_ex_r_incomplete': "Not the same number of images at each position",
        'lib_ex_r_gaps':     "Uneven slice spacing",
        'lib_ex_r_tilt':     "CT with a tilted gantry",
        'lib_ex_r_nouid':    "No unique identifiers (UIDs) in the file",
        'lib_ex_r_private':  "The manufacturer's own format",
    },
    'es': {
        'lib_quick':          "Vistas rápidas",
        'lib_all':            "Todos los estudios",
        'lib_today':          "Hoy",
        'lib_7d':             "Últimos 7 días",
        'lib_unread':         "No leídos",
        'lib_flagged':        "★ Destacados",
        'lib_folders':        "Carpetas",
        'lib_add_folder':     "+ Añadir carpeta…",
        'lib_add_folder_title': "Carpeta para añadir a la biblioteca",
        'lib_more_tip':       "Gestionar el índice",
        'lib_search_ph':      "Buscar nombre, ID, descripción, nota, etiquetas…  (Ctrl+F)",
        'lib_any_date':       "Cualquier fecha",
        'lib_chip_7d':        "7 días",
        'lib_chip_30d':       "30 días",
        'lib_col_patient':    "Paciente",
        'lib_col_id':         "ID",
        'lib_col_sexage':     "Sexo/Edad",
        'lib_col_date':       "Fecha",
        'lib_col_mod':        "Mod.",
        'lib_col_desc':       "Descripción",
        'lib_col_counts':     "Series / Imág.",
        'lib_col_memo':       "Nota",
        'lib_col_loc':        "Ubicación",
        'lib_status':         "Estado",
        'lib_st_unread':      "No leído",
        'lib_st_active':      "En curso",
        'lib_st_done':        "Hecho",
        'lib_star':           "★ Destacar",
        'lib_tags':           "Etiquetas",
        'lib_tags_ph':        "Separadas por comas (p. ej. HCC, LR-4)",
        'lib_memo':           "Nota",
        'lib_memo_ph':        "Notas sobre este estudio",
        'lib_location':       "Ubicación",
        'lib_open':           "Abrir",
        'lib_reveal':         "Mostrar en el Explorador",
        'lib_rescan':         "Volver a escanear",
        'lib_rescan_all':     "Volver a escanear todas las carpetas",
        'lib_rename':         "Cambiar nombre…",
        'lib_rename_label':   "Nombre que se muestra en la lista",
        'lib_remove':         "Quitar de la lista",
        'lib_remove_confirm': "¿Quitar la carpeta '{name}' de la lista?\n\nLa carpeta y sus archivos DICOM no se modifican.",
        'lib_rebuild':        "Reconstruir el índice",
        'lib_export':         "Exportar biblioteca…",
        'lib_import':         "Importar biblioteca…",
        'lib_export_title':   "Carpeta para el archivo de biblioteca (mejor junto al programa)",
        'lib_export_overwrite': "Esta carpeta ya tiene un archivo de biblioteca. ¿Reemplazarlo?\n\n{path}",
        'lib_export_done':    "La biblioteca se exportó.\n\n{path}\n\nSi este archivo está en la misma carpeta que el programa (HwangViewer.exe), el programa lo usa como biblioteca al iniciar. Copie la carpeta a una unidad USB y la lista estará también en otro PC.\n\nLas carpetas DICOM y las de colecciones no se copian. Póngalas en la misma unidad USB y se encontrarán aunque cambie la letra de unidad.\n\nEl archivo contiene nombres e ID de pacientes.",
        'lib_import_title':   "Archivo de biblioteca para importar",
        'lib_msg_exported':   "Biblioteca exportada: {path}",
        'lib_msg_export_failed': "No se pudo exportar la biblioteca: {error}",
        'lib_msg_imported':   "Biblioteca importada  —  {n} carpeta(s) añadidas, {entries} estados/notas combinados",
        'lib_msg_import_failed': "No se pudo importar la biblioteca: {error}",
        'lib_msg_same_file':  "Ese es el archivo de biblioteca en uso.",
        'lib_msg_portable_failed': "No se pudo abrir el archivo de biblioteca junto al programa; se usa la biblioteca de este PC.",
        'lib_msg_switched':   "Ahora se usa el archivo de biblioteca junto al programa: {path}",
        'lib_db_file':        "Archivo de biblioteca: {path}",
        'lib_wipe':           "Borrar todos los datos de la biblioteca…",
        'lib_wipe_confirm':   "Se borrarán de este PC la lista de carpetas, el índice, todos los estados, notas y etiquetas, las tablas de correspondencia de las colecciones anonimizadas y las miniaturas.\nNo se puede deshacer.\n\nLos archivos DICOM no se eliminan. Las carpetas de colecciones también se conservan en el disco, con sus copias y notas. ¿Continuar?",
        'lib_offline':        "Sin conexión",
        'lib_scan_listing':   "Comprobando archivos: {name}",
        'lib_scan_reading':   "Indexando: {name}  {done} / {total}",
        'lib_stop':           "Detener",
        'lib_empty_title':    "Aún no hay carpetas",
        'lib_empty_body':     "Añada una carpeta con archivos DICOM y sus estudios aparecerán aquí.\nLa carpeta y los archivos nunca se mueven ni se modifican. También puede soltar una carpeta en esta página.",
        'lib_no_match':       "Ningún estudio coincide",
        'lib_indexing':       "Indexando…",
        'lib_no_selection':   "Seleccione un estudio para ver sus series y detalles",
        'lib_n_selected':     "{n} estudios seleccionados",
        'lib_n_images':       "{n} imágenes",
        'lib_msg_added':      "Carpeta añadida: {name}",
        'lib_msg_exists':     "La carpeta ya está en la lista: {name}",
        'lib_msg_inside':     "No se añadió: está dentro de la carpeta '{name}', que ya está en la lista.",
        'lib_msg_merged':     "{n} carpeta(s) interiores se fusionaron en '{name}'.",
        'lib_msg_offline':    "No se puede abrir: la unidad no está conectada ({name})",
        'lib_msg_open_many':  "Se abrieron {n} estudios; el resto de la selección no se abrió.",
        'lib_msg_scan_done':  "Indexado {name}  —  {added} archivos nuevos, {removed} eliminados",
        'lib_msg_root_offline': "Carpeta no encontrada (sin conexión): {name}",
        'lib_status_hint':    "W: cambiar al visor  |  Enter / doble clic: abrir  |  Esc: borrar búsqueda",
        'lib_collections':    "Colecciones",
        'lib_cl_new':         "+ Nueva colección…",
        'lib_cl_title':       "Nueva colección",
        'lib_cl_name':        "Nombre",
        'lib_cl_name_ph':     "p. ej. Casos HCC LI-RADS",
        'lib_cl_where':       "Ubicación",
        'lib_cl_change':      "Cambiar…",
        'lib_cl_create':      "Crear",
        'lib_cl_cancel':      "Cancelar",
        'lib_cl_about':       "Los estudios añadidos a la colección se copian en una carpeta nueva aquí. Las carpetas originales no se modifican.",
        'lib_cl_moved':       "No se encuentra la ubicación usada la última vez, así que se propone la predeterminada. Última vez: {path}",
        'lib_cl_synced':      "Esta carpeta se sincroniza con la nube. Las imágenes de pacientes podrían subirse a un servidor externo; elija otra ubicación.",
        'lib_cl_exists':      "Ya existe aquí una carpeta con este nombre. Use otro nombre.",
        'lib_cl_bad_name':    "No se puede crear una colección con este nombre o en esta ubicación.",
        'lib_cl_failed':      "No se pudo crear la colección: {error}",
        'lib_cl_add_to':      "Añadir a la colección",
        'lib_cl_add_new':     "Nueva colección…",
        'lib_cl_empty':       "Esta colección aún no tiene estudios\n\nArrastre estudios de una carpeta hasta el nombre de la colección,\no haga clic derecho en un estudio → 'Añadir a la colección'",
        'lib_cl_take_out':    "Quitar de esta colección…",
        'lib_cl_take_out_confirm':"¿Quitar {n} estudio(s) de la colección '{name}'?\n\nLas copias de la colección van a la papelera de reciclaje. Los archivos de las carpetas originales no se modifican. Se cierran las pestañas del visor abiertas desde esta colección.",
        'lib_cl_only_copy':   "{n} de ellos no están en ninguna otra carpeta de la biblioteca. Si los originales se han eliminado, esta es la última copia.",
        'lib_cl_delete':      "Eliminar colección…",
        'lib_cl_delete_confirm':"¿Qué desea hacer con la colección '{name}' ({n} estudios)?\n\n{path}\n\nMover a la papelera: esta carpeta y sus copias van a la papelera de reciclaje. Los archivos de las carpetas originales no se modifican. Se cierran las pestañas del visor abiertas desde esta colección.\n\nQuitar de la lista: la carpeta se conserva y solo se quita de la lista. '+ Añadir carpeta…' la recupera.",
        'lib_cl_to_trash':    "Mover a la papelera",
        'lib_cl_copying':     "Copiando: {name}  {done} / {total}",
        'lib_cl_msg_made':    "Colección creada: {name}",
        'lib_cl_msg_added':   "Colección añadida a la lista: {name}",
        'lib_cl_msg_copied':  "Copiado a '{name}'  —  {new} archivos nuevos, {old} ya estaban",
        'lib_cl_msg_stopped': "Se detuvo la copia a '{name}'  —  {new} archivos copiados. Añada los mismos estudios de nuevo para continuar.",
        'lib_cl_msg_failed':  "Colección '{name}': {failed} archivo(s) no se pudieron leer ni copiar ({new} archivos nuevos copiados).\n\nCompruebe la unidad de los originales y añada los mismos estudios de nuevo; solo se copia lo que falta.",
        'lib_cl_msg_space':   "No hay espacio suficiente en el disco para copiar todo a '{name}'.\n\nNecesario {need}, libre {free}",
        'lib_cl_msg_error':   "La copia se detuvo: no se puede escribir en la carpeta de '{name}' ({error})",
        'lib_cl_msg_there':   "Ya está en esta colección.",
        'lib_cl_msg_trash_failed':"'{name}': algunos archivos no se pudieron mover a la papelera. Siguen en su sitio.\n\nPuede que la ubicación no tenga papelera (unidad de red, USB) o que un archivo esté en uso. Puede eliminarlos en el Explorador.",
        'lib_an_copies':      "Copias",
        'lib_an_plain':       "Tal cual",
        'lib_an_make':        "Sin datos del paciente (anonimizadas)",
        'lib_an_prefix':      "Número de paciente",
        'lib_an_prefix_eg':   "{code}-001, {code}-002 … en lugar del nombre y el ID",
        'lib_an_prefix_bad':  "Escriba letras o cifras para poner delante del número.",
        'lib_an_dates':       "Fechas de estudio",
        'lib_an_shift':       "Desplazar por paciente",
        'lib_an_remove':      "Quitar",
        'lib_an_shift_about': "Las fechas de cada paciente se desplazan un número de días distinto. Se conservan los intervalos entre estudios y las horas.",
        'lib_an_remove_about':"Se quitan todas las fechas y horas. Ya no se podrán calcular los tiempos de las fases dinámicas ni el SUV de PET.",
        'lib_an_about':       "Los estudios añadidos se copian en archivos nuevos sin nombre, ID, hospital, médicos ni otros datos que identifiquen al paciente. Los originales no se modifican.\n\nLas ecografías se le muestran con todo lo que rodea la imagen borrado; entran las que usted haya revisado. Las demás que pueden llevar texto grabado (capturas de pantalla, informes de dosis) se dejan fuera y se muestran en una lista.\n\nQué número corresponde a cada paciente queda solo en esta biblioteca, no en la carpeta de la colección.",
        'lib_an_mark':        "[Anón.] {name}",
        'lib_an_from':        "Crear una copia anonimizada…",
        'lib_an_from_name':   "{name} anónima",
        'lib_an_table':       "Guardar tabla de correspondencia…",
        'lib_an_table_title': "Archivo para la tabla de correspondencia",
        'lib_an_table_name':  "{name} correspondencia",
        'lib_an_table_head':  "Número|ID del paciente|Nombre|Fecha de nacimiento|Fecha del estudio|Fecha en la copia|Descripción|Accession No.|Study UID original|Study UID de la copia",
        'lib_an_table_done':  "Tabla guardada. Contiene nombres e ID de pacientes; no la envíe junto con la carpeta anonimizada: {path}",
        'lib_tb_inside':     "Este archivo no se puede guardar dentro de una colección anonimizada. Contiene nombres e ID de pacientes, y quien reciba la carpeta los recibiría también. Elija otra ubicación.",
        'lib_tb_synced':     "Esta carpeta se sincroniza con la nube. Los nombres e ID de pacientes podrían subirse a un servidor externo. ¿Guardar de todos modos?",
        'lib_tb_open':       "No se pudo guardar el archivo. Si está abierto en Excel u otro programa, ciérrelo y guarde de nuevo. Si no lo está, elija otra ubicación en la que pueda escribir.",
        'lib_tb_failed':     "No se pudo guardar el archivo: {error}",
        'lib_cl_list':       "Guardar lista de estudios…",
        'lib_cl_list_title': "Archivo para la lista de estudios",
        'lib_cl_list_name':  "{name} estudios",
        'lib_cl_list_head':  "Paciente|ID|Sexo|Edad|Fecha|Modalidad|Descripción|Accession No.|Series|Imágenes",
        'lib_cl_list_done':  "Lista de estudios guardada: {path}",
        'lib_cl_list_names': "Lista de estudios guardada. Contiene nombres e ID de pacientes: {path}",
        'lib_an_nokey':       "'{name}' es una colección anonimizada creada en otra biblioteca. Su tabla de correspondencia no está aquí, así que un paciente podría recibir un segundo número al añadir estudios.\n\nEn el PC donde se creó, use '⋯ → Exportar biblioteca…' y después importe aquí ese archivo con '⋯ → Importar biblioteca…'.",
        'lib_an_left_title':  "Imágenes no incluidas",
        'lib_an_left':        "Se añadieron {new} imágenes nuevas a la colección '{name}'. Estas {n} no se incluyeron:",
        'lib_an_failed':      "{failed} archivo(s) no se incluyeron porque no se pudieron leer o porque no era seguro que se hubieran quitado todos los datos del paciente.",
        'lib_an_look':        "Revise las imágenes antes de entregar las copias. El programa no puede leer el texto que está dentro de una imagen.",
        'lib_an_left_head':   "Estudio|Serie|Imágenes|Motivo",
        'lib_an_r_marked':    "Marcada como imagen con texto grabado",
        'lib_an_r_capture':   "Captura de pantalla o informe",
        'lib_an_r_kind':      "Tipo de imagen que suele llevar texto",
        'lib_an_r_colour':    "Imagen en color (puede tener texto o barra de color)",
        'lib_an_r_overlay':   "Tiene gráficos ocultos en los píxeles",
        'lib_an_r_no_image':  "No es una imagen (informe, estructuras…)",
        'lib_an_r_regions':   "Ecografía: no se sabe dónde está la imagen",
        'lib_an_r_refused':   "Ecografía que usted quitó o no revisó",
        'lib_rv_title':      "Revisar las ecografías",
        'lib_rv_about':      "Todo lo que rodea la imagen se ha borrado en negro. Mírelas una por una: ¿queda algún nombre, número o fecha? Arrastre sobre el texto para borrarlo o quite la imagen. Solo entran las imágenes que se hayan mostrado en la pantalla.",
        'lib_rv_image':      "Imagen {n}",
        'lib_rv_clip':       "Imagen {n}  (clip, {frames} fotogramas)",
        'lib_rv_play':       "Reproducir / parar (S)",
        'lib_rv_refuse':     "Quitar esta imagen (X)",
        'lib_rv_take':       "Volver a incluirla (X)",
        'lib_rv_undo':       "Deshacer borrado (Ctrl+Z)",
        'lib_rv_everywhere': "Borrar lo mismo en todas",
        'lib_rv_everywhere_tip': "Borra también en las demás imágenes del mismo tamaño las zonas que ha borrado aquí.",
        'lib_rv_count':      "{all} en total · entran {going} · sin revisar {unseen} · quitadas {refused}",
        'lib_rv_ok':         "Añadir las {n} revisadas",
        'lib_rv_cancel':     "No añadir ninguna",
        'lib_rv_loading':    "Leyendo…",
        'lib_rv_broken':     "No se puede leer esta imagen. No se incluirá.",
        'lib_rv_careful':    "Según el archivo, toda la pantalla es la imagen, así que casi no se ha borrado nada. Mire con atención: el nombre puede seguir ahí.",
        'lib_rv_really':     "¿Cerrar sin añadir las {n} imágenes revisadas?",
        'lib_an_carry':       "Lo escrito en la colección original también pasa a las copias, salvo números de sujeto, etiquetas y notas. Los campos con un nombre, un número o una fecha no se pasan y se muestran en una lista.",
        'lib_an_carried':     "con lo escrito en {n} de los estudios",
        'lib_an_kept_title':  "Texto no trasladado",
        'lib_an_kept':        "{n} campo(s) no pasaron a '{name}' porque algo en ellos puede revelar quién es el paciente. Si los necesita, escríbalos en la copia sin ese dato. La colección original los conserva.",
        'lib_an_kept_head':   "Número|Estudio|Campo|Encontrado",
        'lib_an_kept_unread': "(no se pudo comprobar: no se pueden leer los archivos originales)",
        'lib_an_look_text':   "Lea también los textos trasladados antes de entregar las copias. El programa no reconoce apodos, profesiones, lugares, nombres de otras personas u hospitales, ni un nombre escrito de forma distinta a la de las imágenes.",
        'lib_cl_purpose':    "Uso",
        'lib_pp_general':    "General",
        'lib_pp_research':   "Investigación",
        'lib_pp_teaching':   "Docencia",
        'lib_pp_general_about':"Estado, etiquetas y nota de cada estudio. El uso se puede cambiar después.",
        'lib_pp_research_about':"Además, para cada estudio: número de sujeto, grupo, momento, y si se incluye o por qué se excluye. El uso se puede cambiar después.",
        'lib_pp_teaching_about':"Además, para cada estudio: título, historia, hallazgos, diagnóstico, diferencial, discusión, nivel y categoría. El uso se puede cambiar después.",
        'lib_f_head_research':"Investigación",
        'lib_f_head_teaching':"Caso",
        'lib_f_subject':     "N.º sujeto",
        'lib_f_group':       "Grupo",
        'lib_f_timepoint':   "Momento",
        'lib_f_decision':    "Inclusión",
        'lib_f_reason':      "Motivo",
        'lib_f_title':       "Título",
        'lib_f_history':     "Historia",
        'lib_f_findings':    "Hallazgos",
        'lib_f_diagnosis':   "Diagnóstico",
        'lib_f_differential':"Diferencial",
        'lib_f_discussion':  "Discusión",
        'lib_f_level':       "Nivel",
        'lib_f_category':    "Categoría",
        'lib_fp_subject':    "p. ej. S-001",
        'lib_fp_group':      "p. ej. Tratamiento",
        'lib_fp_timepoint':  "p. ej. Basal, 3 meses",
        'lib_fp_reason':     "p. ej. Artefacto de movimiento",
        'lib_fp_title':      "p. ej. Masa hepática incidental",
        'lib_v_include':     "Incluido",
        'lib_v_exclude':     "Excluido",
        'lib_v_primary':     "Básico",
        'lib_v_intermediate':"Medio",
        'lib_v_advanced':    "Avanzado",
        'lib_v_neuro':       "Neuro, cabeza y cuello",
        'lib_v_chest':       "Tórax",
        'lib_v_cardiovascular':"Cardiovascular",
        'lib_v_breast':      "Mama",
        'lib_v_gastrointestinal':"Gastrointestinal",
        'lib_v_genitourinary':"Genitourinario",
        'lib_v_musculoskeletal':"Musculoesquelético",
        'lib_v_pediatric':   "Pediatría",
        'lib_v_interventional':"Intervencionismo",
        'lib_v_ultrasound':  "Ecografía",
        'lib_v_nuclear':     "Medicina nuclear",
        'lib_v_other':       "Otro",
        'lib_f_mixed':       "(distintos)",
        'lib_f_private':     "Lo que escriba aquí, las etiquetas y la nota se guardan en la carpeta de la colección y se entregan con las copias. No escriba nombres ni ID de pacientes.",
        'lib_q_hide':        "Ocultar diagnóstico",
        'lib_q_tip':         "Oculta título, hallazgos, diagnóstico, diferencial, discusión, descripción del estudio, etiquetas y nota en la lista y en el visor. La búsqueda tampoco los encuentra. Los nombres de la colección y de las series siguen visibles, y en otras vistas, como 'Todos los estudios', no se oculta nada.",
        'lib_q_show':        "Ver respuesta",
        'lib_q_cover':       "Ocultar respuesta",
        'lib_cl_unwritten':  "Lo escrito en {n} de sus estudios aún no se ha guardado en la carpeta de la colección: la unidad no está conectada o no admite escritura. Si continúa ahora, se perderá.",
        'lib_sf_head':       "Filtros guardados",
        'lib_sf_save':       "Guardar filtro",
        'lib_sf_tip':        "Guardar esta búsqueda y estos filtros en la lista de la izquierda",
        'lib_sf_name':       "Nombre en la lista de la izquierda",
        'lib_sf_there':      "Ya existe un filtro '{name}'. ¿Sustituirlo por las condiciones actuales?",
        'lib_sf_taken':      "Ya existe un filtro con este nombre. Elija otro.",
        'lib_sf_delete':     "Eliminar filtro",
        'lib_sf_msg':        "Filtro guardado: {name}",
        'lib_ex_menu':       "Exportar estudios…",
        'lib_ex_series':     "Exportar solo esta serie…",
        'lib_ex_title':      "Exportar estudios",
        'lib_ex_what':       "Contenido",
        'lib_ex_total':      "Estudios: {studies}, series: {series}, imágenes: {images} ({size})",
        'lib_ex_kind':       "Formato",
        'lib_ex_dicom':      "DICOM (DICOMDIR)",
        'lib_ex_nifti':      "NIfTI (.nii.gz)",
        'lib_ex_dicom_about': "Para otro hospital, en CD o USB. Los archivos se ordenan en carpetas estándar con un directorio (DICOMDIR), de modo que un PACS o un visor pueda leer la carpeta entera.",
        'lib_ex_nifti_about': "Para programas de análisis como 3D Slicer, ITK-SNAP o Python. Las series se convierten en volúmenes, con los parámetros de adquisición en una tabla (series.csv). Las series cuya geometría quedaría mal, como las de espaciado irregular, se omiten y se indican.",
        'lib_ex_dicom_names': "Los archivos conservan el nombre y el ID del paciente. Para investigación o docencia, exporte una copia anonimizada.",
        'lib_ex_nifti_names': "Los archivos no contienen el nombre del paciente, pero las carpetas llevan el número de sujeto o el ID del paciente. Para ocultar el ID, exporte una copia anonimizada.",
        'lib_ex_only':       "Series",
        'lib_ex_only_ph':    "Palabras del nombre, con comas (vacío = todas)",
        'lib_ex_folder':     "Nombre de carpeta",
        'lib_ex_folder_ph':  "Vacío: directamente en esa ubicación (raíz de un USB)",
        'lib_ex_go':         "Exportar",
        'lib_ex_missing':    "Estudios omitidos porque su unidad no está conectada: {n}",
        'lib_ex_none':       "Ninguna serie tiene esto en el nombre.",
        'lib_ex_taken':      "Esa carpeta ya contiene otros archivos. Elija otro nombre.",
        'lib_ex_inside':     "No se puede exportar dentro de la carpeta de una colección. Elija otra ubicación.",
        'lib_ex_gone':       "No se encuentra esa ubicación. Elija otra.",
        'lib_ex_working':    "Exportando: {done} / {total} imágenes",
        'lib_ex_done_dicom': "Imágenes exportadas: {n}. Carpeta: {path}",
        'lib_ex_done_nifti': "Archivos NIfTI creados: {n}. Carpeta: {path}",
        'lib_ex_stopped':    "Se detuvo la exportación.",
        'lib_ex_remains':    "No se pudo eliminar todo lo que quedó sin terminar: otro programa lo está usando. Contiene imágenes de pacientes; elimínelo usted.\n{path}",
        'lib_ex_died':       "La última vez el programa terminó mientras exportaba estudios y quedaron archivos sin terminar. Contienen imágenes de pacientes; revíselos y elimínelos.\n{path}",
        'lib_ex_stopped_dicom': "Se detuvo la exportación. La carpeta sin terminar se eliminó.",
        'lib_ex_stopped_nifti': "Se detuvo la exportación. Archivos ya creados, que siguen ahí: {n}. Carpeta: {path}",
        'lib_ex_space':      "No hay espacio suficiente en el disco para terminar la exportación.\n\nNecesario {need}, libre {free}",
        'lib_ex_error':      "La exportación se detuvo: no se puede escribir en esa ubicación ({error})",
        'lib_ex_failed':     "Archivos que no se pudieron leer y faltan: {failed}. Compruebe la unidad de origen.",
        'lib_ex_nothing':    "No había ninguna imagen que se pudiera exportar.",
        'lib_ex_quit':       "Se están exportando estudios. Si cierra el programa ahora, se detendrá. ¿Cerrarlo de todos modos?",
        'lib_ex_left_title': "Imágenes no exportadas",
        'lib_ex_left':       "Imágenes que no se exportaron: {n}",
        'lib_ex_look_dicom': "Un DICOMDIR solo puede incluir archivos que cumplen el estándar.",
        'lib_ex_look_nifti': "Lo omitido y el motivo también están en series.csv.",
        'lib_ex_r_unreadable': "No se pudo leer la imagen",
        'lib_ex_r_noimage':  "No es una imagen (informe, estructuras…)",
        'lib_ex_r_color':    "Imagen en color",
        'lib_ex_r_position': "Sin posición (radiografía, ecografía, captura…)",
        'lib_ex_r_localizer': "Localizador",
        'lib_ex_r_mosaic':   "Varios cortes en una imagen (mosaico)",
        'lib_ex_r_single':   "Una sola imagen: no forma un volumen",
        'lib_ex_r_incomplete': "Distinto número de imágenes por posición",
        'lib_ex_r_gaps':     "Espaciado irregular entre cortes",
        'lib_ex_r_tilt':     "TC con el gantry inclinado",
        'lib_ex_r_nouid':    "El archivo no tiene identificadores únicos (UID)",
        'lib_ex_r_private':  "Formato propio del fabricante",
    },
    'ja': {
        'lib_quick':          "クイック表示",
        'lib_all':            "すべての検査",
        'lib_today':          "今日",
        'lib_7d':             "過去7日間",
        'lib_unread':         "未読",
        'lib_flagged':        "★ スター付き",
        'lib_folders':        "フォルダ",
        'lib_add_folder':     "+ フォルダを追加…",
        'lib_add_folder_title': "ライブラリに追加するフォルダ",
        'lib_more_tip':       "インデックスの管理",
        'lib_search_ph':      "氏名、ID、検査名、メモ、タグを検索…  (Ctrl+F)",
        'lib_any_date':       "全期間",
        'lib_chip_7d':        "7日",
        'lib_chip_30d':       "30日",
        'lib_col_patient':    "患者",
        'lib_col_id':         "ID",
        'lib_col_sexage':     "性別/年齢",
        'lib_col_date':       "検査日",
        'lib_col_mod':        "種別",
        'lib_col_desc':       "検査名",
        'lib_col_counts':     "シリーズ / 画像",
        'lib_col_memo':       "メモ",
        'lib_col_loc':        "場所",
        'lib_status':         "状態",
        'lib_st_unread':      "未読",
        'lib_st_active':      "進行中",
        'lib_st_done':        "完了",
        'lib_star':           "★ スター",
        'lib_tags':           "タグ",
        'lib_tags_ph':        "カンマ区切り（例: HCC, LR-4）",
        'lib_memo':           "メモ",
        'lib_memo_ph':        "この検査についてのメモ",
        'lib_location':       "場所",
        'lib_open':           "開く",
        'lib_reveal':         "エクスプローラーで表示",
        'lib_rescan':         "再スキャン",
        'lib_rescan_all':     "すべてのフォルダを再スキャン",
        'lib_rename':         "名前を変更…",
        'lib_rename_label':   "一覧に表示する名前",
        'lib_remove':         "一覧から削除",
        'lib_remove_confirm': "フォルダ「{name}」を一覧から削除しますか？\n\nフォルダと DICOM ファイルはそのまま残ります。",
        'lib_rebuild':        "インデックスを再作成",
        'lib_export':         "ライブラリを書き出す…",
        'lib_import':         "ライブラリを読み込む…",
        'lib_export_title':   "ライブラリファイルの保存先フォルダ（プログラムと同じフォルダを推奨）",
        'lib_export_overwrite': "このフォルダにはすでにライブラリファイルがあります。上書きしますか？\n\n{path}",
        'lib_export_done':    "ライブラリを書き出しました。\n\n{path}\n\nこのファイルがプログラム（HwangViewer.exe）と同じフォルダにあると、起動時にこのファイルをライブラリとして使います。フォルダごと USB に入れれば、別の PC でも同じ一覧が表示されます。\n\nDICOM フォルダとコレクションのフォルダはコピーされません。同じ USB に入れておけば、ドライブ文字が変わっても自動的に見つけます。\n\nこのファイルには患者の氏名と ID が含まれます。",
        'lib_import_title':   "読み込むライブラリファイル",
        'lib_msg_exported':   "ライブラリを書き出しました: {path}",
        'lib_msg_export_failed': "ライブラリを書き出せませんでした: {error}",
        'lib_msg_imported':   "ライブラリを読み込みました  —  フォルダ {n} 個を追加、状態・メモ {entries} 件を反映",
        'lib_msg_import_failed': "ライブラリを読み込めませんでした: {error}",
        'lib_msg_same_file':  "現在使用中のライブラリファイルです。",
        'lib_msg_portable_failed': "プログラムの隣のライブラリファイルを開けないため、この PC のライブラリを使用します。",
        'lib_msg_switched':   "プログラムの隣のライブラリファイルを使用します: {path}",
        'lib_db_file':        "ライブラリファイル: {path}",
        'lib_wipe':           "ライブラリのデータをすべて消去…",
        'lib_wipe_confirm':   "フォルダ一覧、インデックス、状態・メモ・タグ、匿名化コレクションの対応表、サムネイルをこの PC からすべて消去します。\n元に戻せません。\n\nDICOM ファイルは削除されません。コレクションのフォルダも、中のコピーとメモと一緒にディスクに残ります。続行しますか？",
        'lib_offline':        "オフライン",
        'lib_scan_listing':   "ファイルを確認中: {name}",
        'lib_scan_reading':   "インデックス作成中: {name}  {done} / {total}",
        'lib_stop':           "停止",
        'lib_empty_title':    "フォルダが登録されていません",
        'lib_empty_body':     "DICOM の入ったフォルダを追加すると、その中の検査が一覧に表示されます。\nフォルダとファイルは移動も変更もしません。フォルダをこの画面にドロップしても追加できます。",
        'lib_no_match':       "条件に合う検査がありません",
        'lib_indexing':       "インデックス作成中…",
        'lib_no_selection':   "検査を選択するとシリーズと情報が表示されます",
        'lib_n_selected':     "{n} 件の検査を選択中",
        'lib_n_images':       "{n} 枚",
        'lib_msg_added':      "フォルダを追加しました: {name}",
        'lib_msg_exists':     "すでに登録されているフォルダです: {name}",
        'lib_msg_inside':     "登録済みのフォルダ「{name}」の中にあるため、追加しませんでした。",
        'lib_msg_merged':     "内側に登録されていたフォルダ {n} 個を「{name}」にまとめました。",
        'lib_msg_offline':    "ドライブが接続されていないため開けません: {name}",
        'lib_msg_open_many':  "一度に開けるのは {n} 件までです。残りは開いていません。",
        'lib_msg_scan_done':  "インデックス完了: {name}  —  新規 {added} 件、削除 {removed} 件",
        'lib_msg_root_offline': "フォルダが見つかりません（オフライン）: {name}",
        'lib_status_hint':    "W: ビューアに切り替え  |  Enter・ダブルクリック: 開く  |  Esc: 検索をクリア",
        'lib_collections':    "コレクション",
        'lib_cl_new':         "+ 新しいコレクション…",
        'lib_cl_title':       "新しいコレクション",
        'lib_cl_name':        "名前",
        'lib_cl_name_ph':     "例: HCC LI-RADS 症例",
        'lib_cl_where':       "保存場所",
        'lib_cl_change':      "変更…",
        'lib_cl_create':      "作成",
        'lib_cl_cancel':      "キャンセル",
        'lib_cl_about':       "コレクションに追加した検査は、この場所の新しいフォルダにコピーされます。元のフォルダは変更されません。",
        'lib_cl_moved':       "前回の保存先が見つからないため、既定の場所に変えました。前回の保存先: {path}",
        'lib_cl_synced':      "クラウドと同期されるフォルダです。患者の画像が外部サーバーに送られる可能性があるため、別の場所を選んでください。",
        'lib_cl_exists':      "この場所には同じ名前のフォルダがすでにあります。別の名前にしてください。",
        'lib_cl_bad_name':    "この名前または場所ではコレクションを作成できません。",
        'lib_cl_failed':      "コレクションを作成できませんでした: {error}",
        'lib_cl_add_to':      "コレクションに追加",
        'lib_cl_add_new':     "新しいコレクション…",
        'lib_cl_empty':       "このコレクションにはまだ検査がありません\n\nフォルダの検査をコレクション名の上にドラッグするか、\n検査を右クリック →「コレクションに追加」を選んでください",
        'lib_cl_take_out':    "このコレクションから外す…",
        'lib_cl_take_out_confirm':"コレクション「{name}」から検査 {n} 件を外しますか？\n\nコレクション内のコピーはごみ箱に移動します。元のフォルダのファイルはそのまま残ります。このコレクションから開いたビューアのタブは閉じます。",
        'lib_cl_only_copy':   "このうち {n} 件はライブラリの他のフォルダにありません。元のファイルが削除されている場合、これが最後のコピーです。",
        'lib_cl_delete':      "コレクションを削除…",
        'lib_cl_delete_confirm':"コレクション「{name}」（検査 {n} 件）をどうしますか？\n\n{path}\n\nごみ箱に移動: このフォルダと中のコピーをごみ箱に移動します。元のフォルダのファイルはそのまま残ります。このコレクションから開いたビューアのタブは閉じます。\n\n一覧から削除: フォルダは残し、一覧からだけ外します。「+ フォルダを追加…」で戻せます。",
        'lib_cl_to_trash':    "ごみ箱に移動",
        'lib_cl_copying':     "コピー中: {name}  {done} / {total}",
        'lib_cl_msg_made':    "コレクションを作成しました: {name}",
        'lib_cl_msg_added':   "コレクションを一覧に追加しました: {name}",
        'lib_cl_msg_copied':  "「{name}」にコピーしました  —  新規 {new} ファイル、既存 {old} ファイル",
        'lib_cl_msg_stopped': "「{name}」へのコピーを中止しました  —  {new} ファイルをコピー済み。同じ検査をもう一度追加すると続きからコピーします。",
        'lib_cl_msg_failed':  "コレクション「{name}」: {failed} ファイルを読み取れず、コピーできませんでした（新規 {new} ファイル）。\n\n元のドライブを確認して同じ検査をもう一度追加すると、足りないファイルだけをコピーします。",
        'lib_cl_msg_space':   "ディスクの空き容量が足りないため、「{name}」にすべてをコピーできませんでした。\n\n必要 {need}、空き {free}",
        'lib_cl_msg_error':   "「{name}」のフォルダに書き込めないため、コピーを中止しました: {error}",
        'lib_cl_msg_there':   "すでにこのコレクションに入っています。",
        'lib_cl_msg_trash_failed':"「{name}」: ごみ箱に移動できなかったファイルがあります。そのファイルはそのまま残っています。\n\nネットワークドライブや USB のようにごみ箱がない場所か、ファイルが使用中の可能性があります。エクスプローラーで直接削除できます。",
        'lib_an_copies':      "コピー",
        'lib_an_plain':       "そのまま",
        'lib_an_make':        "患者情報を消す（匿名化）",
        'lib_an_prefix':      "患者番号",
        'lib_an_prefix_eg':   "氏名と ID の代わりに {code}-001、{code}-002 …",
        'lib_an_prefix_bad':  "番号の前に付ける英字か数字を入力してください。",
        'lib_an_dates':       "検査日",
        'lib_an_shift':       "患者ごとにずらす",
        'lib_an_remove':      "すべて消す",
        'lib_an_shift_about': "患者ごとに異なる日数だけずらします。検査の間隔と撮影時刻はそのままです。",
        'lib_an_remove_about':"日付と時刻をすべて消します。ダイナミック撮影の時間間隔や PET の SUV は計算できなくなります。",
        'lib_an_about':       "コレクションに入れた検査は、氏名、ID、病院、医師など、個人がわかる情報を消した新しいファイルとしてコピーされます。元のファイルは変わりません。\n\n超音波画像は、画像の外側の文字を消した結果を表示し、確認したものだけを入れます。そのほか文字が写り込んでいる可能性のある画像（画面キャプチャ、線量レポートなど）は除き、一覧でお知らせします。\n\nどの番号が誰なのかはこのライブラリにだけ残り、コレクションのフォルダには入りません。",
        'lib_an_mark':        "[匿名] {name}",
        'lib_an_from':        "匿名化コピーを作成…",
        'lib_an_from_name':   "{name} 匿名",
        'lib_an_table':       "対応表を保存…",
        'lib_an_table_title': "対応表の保存先ファイル",
        'lib_an_table_name':  "{name} 対応表",
        'lib_an_table_head':  "番号|患者 ID|氏名|生年月日|検査日|コピーの検査日|検査名|Accession No.|元の Study UID|コピーの Study UID",
        'lib_an_table_done':  "対応表を保存しました。氏名と患者 ID が含まれるため、匿名化したフォルダと一緒に送らないでください: {path}",
        'lib_tb_inside':     "匿名化コレクションのフォルダの中には保存できません。このファイルには患者の氏名と ID が含まれるため、フォルダを渡すと一緒に渡ってしまいます。別の場所を選んでください。",
        'lib_tb_synced':     "クラウドと同期されるフォルダです。患者の氏名と ID が外部サーバーに送られる可能性があります。それでも保存しますか？",
        'lib_tb_open':       "ファイルを保存できませんでした。Excel などで開かれている場合は、閉じてからもう一度保存してください。開いていない場合は、書き込みできる別の場所を選んでください。",
        'lib_tb_failed':     "ファイルを保存できませんでした: {error}",
        'lib_cl_list':       "検査一覧を保存…",
        'lib_cl_list_title': "検査一覧の保存先ファイル",
        'lib_cl_list_name':  "{name} 検査一覧",
        'lib_cl_list_head':  "患者|ID|性別|年齢|検査日|種別|検査名|Accession No.|シリーズ|画像",
        'lib_cl_list_done':  "検査一覧を保存しました: {path}",
        'lib_cl_list_names': "検査一覧を保存しました。患者の氏名と ID が含まれています: {path}",
        'lib_an_nokey':       "「{name}」は別のライブラリで作られた匿名化コレクションです。ここには対応表がないため、検査を追加すると同じ患者に別の番号が付く可能性があります。\n\n作成した PC で「⋯ → ライブラリを書き出す…」で保存したファイルを、ここで「⋯ → ライブラリを読み込む…」で読み込むと追加できます。",
        'lib_an_left_title':  "入れなかった画像",
        'lib_an_left':        "コレクション「{name}」に新しく入れた画像は {new} 枚です。次の {n} 枚は入れませんでした。",
        'lib_an_failed':      "{failed} 個のファイルは、読み取れなかったか、患者情報がすべて消えたことを確認できなかったため、入れませんでした。",
        'lib_an_look':        "コピーを渡す前に、画像をひととおり確認してください。画像の中に写り込んだ文字はプログラムでは読み取れません。",
        'lib_an_left_head':   "検査|シリーズ|画像|理由",
        'lib_an_r_marked':    "文字の写り込みありと記録された画像",
        'lib_an_r_capture':   "画面キャプチャまたはレポート",
        'lib_an_r_kind':      "文字が写り込むことの多い種類の画像",
        'lib_an_r_colour':    "カラー画像（文字やカラーバーの可能性）",
        'lib_an_r_overlay':   "画素の中に図形が重ねられている",
        'lib_an_r_no_image':  "画像ではないデータ（レポート、構造など）",
        'lib_an_r_regions':   "超音波：画像の位置が不明",
        'lib_an_r_refused':   "確認画面で外した、または見ていない超音波画像",
        'lib_rv_title':      "超音波画像の確認",
        'lib_rv_about':      "画像の外側はすべて黒く消しました。氏名、番号、日付が残っていないか、1 枚ずつ確認してください。残った文字はマウスでドラッグして消すか、その画像を外してください。一度画面に表示された画像だけを入れます。",
        'lib_rv_image':      "画像 {n}",
        'lib_rv_clip':       "画像 {n}  (動画、{frames} フレーム)",
        'lib_rv_play':       "再生 / 停止 (S)",
        'lib_rv_refuse':     "この画像を外す (X)",
        'lib_rv_take':       "入れ直す (X)",
        'lib_rv_undo':       "消した所を戻す (Ctrl+Z)",
        'lib_rv_everywhere': "すべての画像で同じ所を消す",
        'lib_rv_everywhere_tip': "ここでドラッグして消した所を、同じ大きさのほかの画像でも消します。",
        'lib_rv_count':      "全 {all} 枚 · 入れる {going} · 未確認 {unseen} · 外す {refused}",
        'lib_rv_ok':         "確認した {n} 枚を入れる",
        'lib_rv_cancel':     "入れない",
        'lib_rv_loading':    "読み込み中…",
        'lib_rv_broken':     "読み取れない画像です。入れません。",
        'lib_rv_careful':    "ファイルには画面全体が画像だと書かれているため、ほとんど消していません。氏名がそのまま残っている可能性があるので、よく確認してください。",
        'lib_rv_really':     "確認した {n} 枚を入れずに閉じますか？",
        'lib_an_carry':       "元のコレクションに入力した内容もコピーに入れます（対象者番号、タグ、メモは除く）。氏名、番号、日付を含む欄は移さず、一覧でお知らせします。",
        'lib_an_carried':     "入力した内容も移しました（検査 {n} 件）",
        'lib_an_kept_title':  "移さなかった内容",
        'lib_an_kept':        "次の {n} 欄は、患者が誰かわかる文字が含まれているため「{name}」に移しませんでした。必要な場合は、その部分を除いてコピーに直接入力してください。元のコレクションの内容はそのまま残っています。",
        'lib_an_kept_head':   "番号|検査|欄|見つかった文字",
        'lib_an_kept_unread': "（元のファイルを読み取れず、確認できませんでした）",
        'lib_an_look_text':   "コピーを渡す前に、移した内容も一度読んでください。あだ名、職業、住んでいる場所、ほかの人や病院の名前、画像の情報と違う表記の氏名は、プログラムでは見分けられません。",
        'lib_cl_purpose':    "用途",
        'lib_pp_general':    "一般",
        'lib_pp_research':   "研究",
        'lib_pp_teaching':   "教育",
        'lib_pp_general_about':"検査ごとに状態、タグ、メモを入力します。用途は後で変更できます。",
        'lib_pp_research_about':"検査ごとに対象者番号、群、時点、組み入れの可否と除外理由も入力します。用途は後で変更できます。",
        'lib_pp_teaching_about':"検査ごとにタイトル、病歴、所見、診断、鑑別診断、考察、難易度、分野も入力します。用途は後で変更できます。",
        'lib_f_head_research':"研究情報",
        'lib_f_head_teaching':"症例情報",
        'lib_f_subject':     "対象者番号",
        'lib_f_group':       "群",
        'lib_f_timepoint':   "時点",
        'lib_f_decision':    "組み入れ",
        'lib_f_reason':      "除外理由",
        'lib_f_title':       "タイトル",
        'lib_f_history':     "病歴",
        'lib_f_findings':    "所見",
        'lib_f_diagnosis':   "診断",
        'lib_f_differential':"鑑別診断",
        'lib_f_discussion':  "考察",
        'lib_f_level':       "難易度",
        'lib_f_category':    "分野",
        'lib_fp_subject':    "例: S-001",
        'lib_fp_group':      "例: 治療群",
        'lib_fp_timepoint':  "例: 治療前、3か月",
        'lib_fp_reason':     "例: 体動アーチファクト",
        'lib_fp_title':      "例: 偶然見つかった肝腫瘤",
        'lib_v_include':     "組み入れ",
        'lib_v_exclude':     "除外",
        'lib_v_primary':     "初級",
        'lib_v_intermediate':"中級",
        'lib_v_advanced':    "上級",
        'lib_v_neuro':       "神経・頭頸部",
        'lib_v_chest':       "胸部",
        'lib_v_cardiovascular':"心血管",
        'lib_v_breast':      "乳腺",
        'lib_v_gastrointestinal':"消化器",
        'lib_v_genitourinary':"泌尿生殖器",
        'lib_v_musculoskeletal':"骨軟部",
        'lib_v_pediatric':   "小児",
        'lib_v_interventional':"IVR",
        'lib_v_ultrasound':  "超音波",
        'lib_v_nuclear':     "核医学",
        'lib_v_other':       "その他",
        'lib_f_mixed':       "(異なる値)",
        'lib_f_private':     "ここに入力した内容とタグ、メモはコレクションのフォルダに保存され、コピーと一緒に渡されます。患者の氏名やIDは書かないでください。",
        'lib_q_hide':        "診断を隠す",
        'lib_q_tip':         "タイトル、所見、診断、鑑別診断、考察、検査名、タグ、メモを一覧とビューアで隠します。隠した内容は検索にも出ません。コレクション名とシリーズ名はそのまま表示され、「すべての検査」などの他の表示では隠しません。",
        'lib_q_show':        "答えを見る",
        'lib_q_cover':       "答えを隠す",
        'lib_cl_unwritten':  "検査{n}件に入力した内容が、まだコレクションのフォルダに保存されていません。ドライブが接続されていないか、書き込めない状態です。このまま続けると、その内容は失われます。",
        'lib_sf_head':       "保存したフィルター",
        'lib_sf_save':       "フィルターを保存",
        'lib_sf_tip':        "今の検索語とフィルターを左の一覧に保存",
        'lib_sf_name':       "左の一覧に表示する名前",
        'lib_sf_there':      "フィルター「{name}」はすでにあります。今の条件に置き換えますか？",
        'lib_sf_taken':      "この名前のフィルターはすでにあります。別の名前にしてください。",
        'lib_sf_delete':     "フィルターを削除",
        'lib_sf_msg':        "フィルターを保存しました: {name}",
        'lib_ex_menu':       "検査を書き出す…",
        'lib_ex_series':     "このシリーズだけ書き出す…",
        'lib_ex_title':      "検査の書き出し",
        'lib_ex_what':       "内容",
        'lib_ex_total':      "検査 {studies} 件、シリーズ {series} 件、画像 {images} 枚 ({size})",
        'lib_ex_kind':       "形式",
        'lib_ex_dicom':      "DICOM (DICOMDIR)",
        'lib_ex_nifti':      "NIfTI (.nii.gz)",
        'lib_ex_dicom_about': "CD や USB で他の病院に渡すための形式です。ファイルを規格どおりのフォルダに整理して一覧 (DICOMDIR) を作るので、相手の PACS やビューアでフォルダごと読み込めます。",
        'lib_ex_nifti_about': "3D Slicer、ITK-SNAP、Python などの解析プログラム用の形式です。シリーズをボリュームファイルに変換し、撮影条件を表 (series.csv) に保存します。スライス間隔が不均一なシリーズなど、位置が不正確になるものは除いてお知らせします。",
        'lib_ex_dicom_names': "患者の氏名と ID がそのまま入ります。研究や教育に使う場合は匿名化コピーを書き出してください。",
        'lib_ex_nifti_names': "ファイルの中に患者の氏名は入りませんが、フォルダ名に対象者番号または患者 ID が入ります。ID を隠すには匿名化コピーを書き出してください。",
        'lib_ex_only':       "シリーズ",
        'lib_ex_only_ph':    "シリーズ名に含まれる語 (カンマ区切り、空欄ならすべて)",
        'lib_ex_folder':     "フォルダ名",
        'lib_ex_folder_ph':  "空欄なら保存場所に直接 (USB の一番上に置くとき)",
        'lib_ex_go':         "書き出す",
        'lib_ex_missing':    "選んだ検査のうち {n} 件は、ドライブが接続されていないため含まれません。",
        'lib_ex_none':       "この語を名前に含むシリーズはありません。",
        'lib_ex_taken':      "そのフォルダにはすでに他のファイルがあります。別の名前にしてください。",
        'lib_ex_inside':     "コレクションのフォルダの中には書き出せません。別の場所を選んでください。",
        'lib_ex_gone':       "保存場所が見つかりません。別の場所を選んでください。",
        'lib_ex_working':    "書き出し中: 画像 {done} / {total}",
        'lib_ex_done_dicom': "画像 {n} 枚を書き出しました: {path}",
        'lib_ex_done_nifti': "NIfTI ファイルを {n} 個作成しました: {path}",
        'lib_ex_stopped':    "書き出しを中止しました。",
        'lib_ex_remains':    "ほかのプログラムが使用中のため、作りかけのファイルをすべては削除できませんでした。患者の画像が入っているので、手動で削除してください。\n{path}",
        'lib_ex_died':       "前回、検査の書き出し中にプログラムが終了したため、作りかけのファイルが残っています。患者の画像が入っているので、確認して削除してください。\n{path}",
        'lib_ex_stopped_dicom': "書き出しを中止しました。作りかけのフォルダは削除しました。",
        'lib_ex_stopped_nifti': "書き出しを中止しました。それまでに作成した {n} 個のファイルは残っています: {path}",
        'lib_ex_space':      "ディスクの空き容量が足りないため、書き出しを完了できませんでした。\n\n必要 {need}、空き {free}",
        'lib_ex_error':      "保存場所に書き込めないため、書き出しを中止しました: {error}",
        'lib_ex_failed':     "{failed} 個のファイルは読み取れず、含まれていません。元のドライブを確認してください。",
        'lib_ex_nothing':    "書き出せる画像がありませんでした。",
        'lib_ex_quit':       "検査を書き出しています。今終了すると書き出しは中止されます。終了しますか？",
        'lib_ex_left_title': "書き出さなかった画像",
        'lib_ex_left':       "次の画像 {n} 枚は書き出しませんでした。",
        'lib_ex_look_dicom': "DICOMDIR には規格に合ったファイルだけを入れられます。",
        'lib_ex_look_nifti': "除いたシリーズと理由は series.csv にも書かれています。",
        'lib_ex_r_unreadable': "画像を読み取れない",
        'lib_ex_r_noimage':  "画像ではないデータ (レポート、構造など)",
        'lib_ex_r_color':    "カラー画像",
        'lib_ex_r_position': "位置情報がない (X 線、超音波、画面キャプチャなど)",
        'lib_ex_r_localizer': "位置決め画像 (localizer)",
        'lib_ex_r_mosaic':   "複数スライスを 1 枚にまとめた画像 (mosaic)",
        'lib_ex_r_single':   "1 枚だけでボリュームにならない",
        'lib_ex_r_incomplete': "位置ごとの画像数が異なる",
        'lib_ex_r_gaps':     "スライス間隔が一定でない",
        'lib_ex_r_tilt':     "ガントリーを傾けた CT",
        'lib_ex_r_nouid':    "固有番号 (UID) がない",
        'lib_ex_r_private':  "メーカー独自の形式",
    },
    'zh': {
        'lib_quick':          "快速查看",
        'lib_all':            "全部检查",
        'lib_today':          "今天",
        'lib_7d':             "最近7天",
        'lib_unread':         "未读",
        'lib_flagged':        "★ 已标星",
        'lib_folders':        "文件夹",
        'lib_add_folder':     "+ 添加文件夹…",
        'lib_add_folder_title': "要添加到资料库的文件夹",
        'lib_more_tip':       "管理索引",
        'lib_search_ph':      "搜索姓名、ID、检查名称、备注、标签…  (Ctrl+F)",
        'lib_any_date':       "全部日期",
        'lib_chip_7d':        "7天",
        'lib_chip_30d':       "30天",
        'lib_col_patient':    "患者",
        'lib_col_id':         "ID",
        'lib_col_sexage':     "性别/年龄",
        'lib_col_date':       "检查日期",
        'lib_col_mod':        "类型",
        'lib_col_desc':       "检查名称",
        'lib_col_counts':     "序列 / 图像",
        'lib_col_memo':       "备注",
        'lib_col_loc':        "位置",
        'lib_status':         "状态",
        'lib_st_unread':      "未读",
        'lib_st_active':      "进行中",
        'lib_st_done':        "完成",
        'lib_star':           "★ 标星",
        'lib_tags':           "标签",
        'lib_tags_ph':        "用逗号分隔（例如 HCC, LR-4）",
        'lib_memo':           "备注",
        'lib_memo_ph':        "关于此检查的备注",
        'lib_location':       "位置",
        'lib_open':           "打开",
        'lib_reveal':         "在资源管理器中显示",
        'lib_rescan':         "重新扫描",
        'lib_rescan_all':     "重新扫描所有文件夹",
        'lib_rename':         "重命名…",
        'lib_rename_label':   "列表中显示的名称",
        'lib_remove':         "从列表中移除",
        'lib_remove_confirm': "要从列表中移除文件夹“{name}”吗？\n\n文件夹和 DICOM 文件保持不变。",
        'lib_rebuild':        "重建索引",
        'lib_export':         "导出资料库…",
        'lib_import':         "导入资料库…",
        'lib_export_title':   "保存资料库文件的文件夹（建议与程序放在同一文件夹）",
        'lib_export_overwrite': "此文件夹中已有资料库文件。是否覆盖？\n\n{path}",
        'lib_export_done':    "资料库已导出。\n\n{path}\n\n当此文件与程序（HwangViewer.exe）位于同一文件夹时，程序启动时会将其用作资料库。把整个文件夹复制到 U 盘，在其他电脑上也能看到同样的列表。\n\nDICOM 文件夹和合集文件夹不会被复制。把它们放在同一个 U 盘上，即使盘符改变也能自动找到。\n\n此文件包含患者姓名和 ID。",
        'lib_import_title':   "要导入的资料库文件",
        'lib_msg_exported':   "资料库已导出: {path}",
        'lib_msg_export_failed': "无法导出资料库: {error}",
        'lib_msg_imported':   "资料库已导入  —  添加 {n} 个文件夹，合并 {entries} 条状态/备注",
        'lib_msg_import_failed': "无法导入资料库: {error}",
        'lib_msg_same_file':  "这是当前正在使用的资料库文件。",
        'lib_msg_portable_failed': "无法打开程序旁边的资料库文件，正在使用此电脑的资料库。",
        'lib_msg_switched':   "现在使用程序旁边的资料库文件: {path}",
        'lib_db_file':        "资料库文件: {path}",
        'lib_wipe':           "清除所有资料库数据…",
        'lib_wipe_confirm':   "将从此电脑清除文件夹列表、索引、所有状态、备注和标签、匿名合集的对照表以及缩略图。\n此操作无法撤销。\n\nDICOM 文件不会被删除。合集文件夹及其中的副本和备注也会保留在磁盘上。是否继续？",
        'lib_offline':        "离线",
        'lib_scan_listing':   "正在检查文件: {name}",
        'lib_scan_reading':   "正在建立索引: {name}  {done} / {total}",
        'lib_stop':           "停止",
        'lib_empty_title':    "尚未添加文件夹",
        'lib_empty_body':     "添加包含 DICOM 文件的文件夹后，其中的检查会显示在列表中。\n文件夹和文件不会被移动或修改。也可以将文件夹拖放到此页面。",
        'lib_no_match':       "没有符合条件的检查",
        'lib_indexing':       "正在建立索引…",
        'lib_no_selection':   "选择检查后显示其序列和信息",
        'lib_n_selected':     "已选择 {n} 个检查",
        'lib_n_images':       "{n} 张",
        'lib_msg_added':      "已添加文件夹: {name}",
        'lib_msg_exists':     "该文件夹已在列表中: {name}",
        'lib_msg_inside':     "未添加：它位于已在列表中的文件夹“{name}”内。",
        'lib_msg_merged':     "其中已登记的 {n} 个文件夹已合并到“{name}”。",
        'lib_msg_offline':    "无法打开：驱动器未连接（{name}）",
        'lib_msg_open_many':  "一次最多打开 {n} 个检查，其余未打开。",
        'lib_msg_scan_done':  "索引完成: {name}  —  新增 {added} 个文件，移除 {removed} 个",
        'lib_msg_root_offline': "找不到文件夹（离线）: {name}",
        'lib_status_hint':    "W: 切换到查看器  |  Enter / 双击: 打开  |  Esc: 清除搜索",
        'lib_collections':    "合集",
        'lib_cl_new':         "+ 新建合集…",
        'lib_cl_title':       "新建合集",
        'lib_cl_name':        "名称",
        'lib_cl_name_ph':     "例如：HCC LI-RADS 病例",
        'lib_cl_where':       "保存位置",
        'lib_cl_change':      "更改…",
        'lib_cl_create':      "创建",
        'lib_cl_cancel':      "取消",
        'lib_cl_about':       "加入合集的检查会复制到此位置的新文件夹中。原文件夹不会改变。",
        'lib_cl_moved':       "找不到上次使用的位置，已改为默认位置。上次的位置: {path}",
        'lib_cl_synced':      "此文件夹会与云端同步，患者影像可能被上传到外部服务器，请选择其他位置。",
        'lib_cl_exists':      "此位置已有同名文件夹，请使用其他名称。",
        'lib_cl_bad_name':    "无法用此名称或在此位置创建合集。",
        'lib_cl_failed':      "无法创建合集: {error}",
        'lib_cl_add_to':      "加入合集",
        'lib_cl_add_new':     "新建合集…",
        'lib_cl_empty':       "此合集中还没有检查\n\n将文件夹中的检查拖到合集名称上，\n或右键单击检查 →“加入合集”",
        'lib_cl_take_out':    "从此合集移出…",
        'lib_cl_take_out_confirm':"要从合集“{name}”移出 {n} 个检查吗？\n\n合集中的副本会移到回收站。原文件夹中的文件保持不变。从此合集打开的查看器标签页会关闭。",
        'lib_cl_only_copy':   "其中 {n} 个检查不在资料库的其他文件夹中。如果原文件已删除，这就是最后一份副本。",
        'lib_cl_delete':      "删除合集…",
        'lib_cl_delete_confirm':"如何处理合集“{name}”（{n} 个检查）？\n\n{path}\n\n移到回收站: 此文件夹及其中的副本会移到回收站。原文件夹中的文件保持不变。从此合集打开的查看器标签页会关闭。\n\n从列表中移除: 保留文件夹，仅从列表中移除。可用“+ 添加文件夹…”重新加入。",
        'lib_cl_to_trash':    "移到回收站",
        'lib_cl_copying':     "正在复制: {name}  {done} / {total}",
        'lib_cl_msg_made':    "已创建合集: {name}",
        'lib_cl_msg_added':   "已将合集加入列表: {name}",
        'lib_cl_msg_copied':  "已复制到“{name}”  —  新文件 {new} 个，已有 {old} 个",
        'lib_cl_msg_stopped': "已停止复制到“{name}”  —  已复制 {new} 个文件。再次加入相同的检查即可继续。",
        'lib_cl_msg_failed':  "合集“{name}”: 有 {failed} 个文件无法读取，未能复制（新复制 {new} 个）。\n\n请检查原文件所在的驱动器，再次加入相同的检查，只会复制缺少的文件。",
        'lib_cl_msg_space':   "磁盘空间不足，无法全部复制到“{name}”。\n\n需要 {need}，剩余 {free}",
        'lib_cl_msg_error':   "无法写入“{name}”的文件夹，复制已停止: {error}",
        'lib_cl_msg_there':   "该检查已在此合集中。",
        'lib_cl_msg_trash_failed':"“{name}”: 有些文件无法移到回收站，仍保留在原处。\n\n该位置可能没有回收站（网络驱动器、U 盘），或文件正在使用中。可以在资源管理器中直接删除。",
        'lib_an_copies':      "副本",
        'lib_an_plain':       "原样",
        'lib_an_make':        "去除患者信息（匿名化）",
        'lib_an_prefix':      "患者编号",
        'lib_an_prefix_eg':   "以 {code}-001、{code}-002 … 代替姓名和 ID",
        'lib_an_prefix_bad':  "请输入编号前的字母或数字。",
        'lib_an_dates':       "检查日期",
        'lib_an_shift':       "按患者移动",
        'lib_an_remove':      "全部去除",
        'lib_an_shift_about': "每位患者移动不同的天数。检查之间的间隔和拍摄时间保持不变。",
        'lib_an_remove_about':"去除所有日期和时间。之后无法再计算动态增强各期的时间间隔和 PET SUV。",
        'lib_an_about':       "加入合集的检查会复制为新文件，其中的姓名、ID、医院、医生等可识别身份的信息均已去除。原文件不会改变。\n\n超声图像会先擦除图像区域以外的内容并显示给您，只放入您看过的图像。其他可能带有烧录文字的图像（屏幕截图、剂量报告等）不会放入，并会列出清单。\n\n哪个编号对应哪位患者只保存在此资料库中，不会写入合集文件夹。",
        'lib_an_mark':        "[匿名] {name}",
        'lib_an_from':        "创建匿名副本…",
        'lib_an_from_name':   "{name} 匿名",
        'lib_an_table':       "保存对照表…",
        'lib_an_table_title': "对照表的保存文件",
        'lib_an_table_name':  "{name} 对照表",
        'lib_an_table_head':  "编号|患者 ID|姓名|出生日期|检查日期|副本中的检查日期|检查名称|Accession No.|原 Study UID|副本 Study UID",
        'lib_an_table_done':  "对照表已保存。其中含有患者姓名和 ID，请勿与匿名化文件夹一起发送: {path}",
        'lib_tb_inside':     "不能保存在匿名合集的文件夹内。该文件含有患者姓名和 ID，交出文件夹时会一并交出。请选择其他位置。",
        'lib_tb_synced':     "此文件夹会与云服务同步，患者姓名和 ID 可能被上传到外部服务器。仍要保存吗？",
        'lib_tb_open':       "无法保存文件。如果该文件正在 Excel 等程序中打开，请先关闭再保存；如果没有打开，请选择其他可写入的位置。",
        'lib_tb_failed':     "无法保存文件: {error}",
        'lib_cl_list':       "保存检查列表…",
        'lib_cl_list_title': "检查列表的保存文件",
        'lib_cl_list_name':  "{name} 检查列表",
        'lib_cl_list_head':  "患者|ID|性别|年龄|检查日期|类型|检查名称|Accession No.|序列|图像",
        'lib_cl_list_done':  "检查列表已保存: {path}",
        'lib_cl_list_names': "检查列表已保存，其中含有患者姓名和 ID: {path}",
        'lib_an_nokey':       "“{name}”是在另一个资料库中创建的匿名合集。这里没有它的对照表，添加检查时同一患者可能得到另一个编号。\n\n请在创建它的电脑上用“⋯ → 导出资料库…”保存文件，再在这里用“⋯ → 导入资料库…”导入，之后即可添加。",
        'lib_an_left_title':  "未放入的图像",
        'lib_an_left':        "合集“{name}”新放入 {new} 张图像。以下 {n} 张未放入：",
        'lib_an_failed':      "有 {failed} 个文件无法读取，或无法确认患者信息已全部去除，因此未放入。",
        'lib_an_look':        "交出副本之前，请先浏览一遍图像。程序无法读取图像中的文字。",
        'lib_an_left_head':   "检查|序列|图像|原因",
        'lib_an_r_marked':    "标记为带有烧录文字",
        'lib_an_r_capture':   "屏幕截图或报告",
        'lib_an_r_kind':      "通常带有文字的图像类型",
        'lib_an_r_colour':    "彩色图像（可能有文字或色条）",
        'lib_an_r_overlay':   "像素中叠加了图形",
        'lib_an_r_no_image':  "不是图像（报告、结构等）",
        'lib_an_r_regions':   "超声：图像位置不明",
        'lib_an_r_refused':   "在确认窗口中去掉或没有看过的超声图像",
        'lib_rv_title':      "确认超声图像",
        'lib_rv_about':      "图像区域以外的内容已全部涂黑。请逐张查看是否还留有姓名、编号或日期。剩下的文字可以用鼠标拖动擦除，也可以去掉该图像。只放入在屏幕上显示过的图像。",
        'lib_rv_image':      "图像 {n}",
        'lib_rv_clip':       "图像 {n}  (动态，{frames} 帧)",
        'lib_rv_play':       "播放 / 停止 (S)",
        'lib_rv_refuse':     "去掉此图像 (X)",
        'lib_rv_take':       "重新放入 (X)",
        'lib_rv_undo':       "撤销擦除 (Ctrl+Z)",
        'lib_rv_everywhere': "在所有图像中擦除相同位置",
        'lib_rv_everywhere_tip': "在此处拖动擦除的位置，也会在其他相同大小的图像中擦除。",
        'lib_rv_count':      "共 {all} 张 · 放入 {going} · 尚未查看 {unseen} · 去掉 {refused}",
        'lib_rv_ok':         "放入已确认的 {n} 张",
        'lib_rv_cancel':     "不放入",
        'lib_rv_loading':    "正在读取…",
        'lib_rv_broken':     "无法读取此图像，不会放入。",
        'lib_rv_careful':    "文件写明整个屏幕都是图像，因此几乎没有擦除任何内容。姓名可能仍在，请仔细查看。",
        'lib_rv_really':     "不放入已确认的 {n} 张图像就关闭吗？",
        'lib_an_carry':       "在原合集中填写的内容也会放入副本（受试者编号、标签和备注除外）。含有姓名、号码或日期的栏目不会移入，并会列出清单。",
        'lib_an_carried':     "填写的内容也已移入（{n} 个检查）",
        'lib_an_kept_title':  "未移入的内容",
        'lib_an_kept':        "以下 {n} 个栏目含有可识别患者身份的文字，因此未移入“{name}”。如有需要，请去掉该部分后直接填写到副本中。原合集中的内容保持不变。",
        'lib_an_kept_head':   "编号|检查|栏目|发现的文字",
        'lib_an_kept_unread': "（无法读取原文件，未能检查）",
        'lib_an_look_text':   "交出副本之前，也请阅读一遍移入的内容。程序无法识别绰号、职业、住处、其他人或其他医院的名称，以及与图像信息写法不同的姓名。",
        'lib_cl_purpose':    "用途",
        'lib_pp_general':    "一般",
        'lib_pp_research':   "研究",
        'lib_pp_teaching':   "教学",
        'lib_pp_general_about':"为每个检查填写状态、标签和备注。用途以后可以更改。",
        'lib_pp_research_about':"还可为每个检查填写受试者编号、组别、时间点、是否纳入及排除原因。用途以后可以更改。",
        'lib_pp_teaching_about':"还可为每个检查填写标题、病史、所见、诊断、鉴别诊断、讨论、难度和专业。用途以后可以更改。",
        'lib_f_head_research':"研究信息",
        'lib_f_head_teaching':"病例信息",
        'lib_f_subject':     "受试者编号",
        'lib_f_group':       "组别",
        'lib_f_timepoint':   "时间点",
        'lib_f_decision':    "是否纳入",
        'lib_f_reason':      "排除原因",
        'lib_f_title':       "标题",
        'lib_f_history':     "病史",
        'lib_f_findings':    "所见",
        'lib_f_diagnosis':   "诊断",
        'lib_f_differential':"鉴别诊断",
        'lib_f_discussion':  "讨论",
        'lib_f_level':       "难度",
        'lib_f_category':    "专业",
        'lib_fp_subject':    "例如 S-001",
        'lib_fp_group':      "例如 治疗组",
        'lib_fp_timepoint':  "例如 治疗前、3 个月",
        'lib_fp_reason':     "例如 运动伪影",
        'lib_fp_title':      "例如 偶然发现的肝脏肿块",
        'lib_v_include':     "纳入",
        'lib_v_exclude':     "排除",
        'lib_v_primary':     "初级",
        'lib_v_intermediate':"中级",
        'lib_v_advanced':    "高级",
        'lib_v_neuro':       "神经、头颈",
        'lib_v_chest':       "胸部",
        'lib_v_cardiovascular':"心血管",
        'lib_v_breast':      "乳腺",
        'lib_v_gastrointestinal':"消化",
        'lib_v_genitourinary':"泌尿生殖",
        'lib_v_musculoskeletal':"骨肌",
        'lib_v_pediatric':   "儿科",
        'lib_v_interventional':"介入",
        'lib_v_ultrasound':  "超声",
        'lib_v_nuclear':     "核医学",
        'lib_v_other':       "其他",
        'lib_f_mixed':       "（不相同）",
        'lib_f_private':     "这里填写的内容以及标签、备注保存在合集文件夹中，会随副本一起交出。请勿填写患者姓名或 ID。",
        'lib_q_hide':        "隐藏诊断",
        'lib_q_tip':         "在列表和阅片器中隐藏标题、所见、诊断、鉴别诊断、讨论、检查名称、标签和备注。隐藏的内容也不会被搜索到。合集名称和序列名称仍然可见；在“全部检查”等其他视图中不隐藏。",
        'lib_q_show':        "显示答案",
        'lib_q_cover':       "隐藏答案",
        'lib_cl_unwritten':  "有 {n} 个检查中填写的内容尚未保存到合集文件夹：驱动器未连接或无法写入。现在继续的话，这些内容将会丢失。",
        'lib_sf_head':       "已保存的筛选",
        'lib_sf_save':       "保存筛选",
        'lib_sf_tip':        "将当前搜索词和筛选条件保存到左侧列表",
        'lib_sf_name':       "左侧列表中显示的名称",
        'lib_sf_there':      "已有名为“{name}”的筛选。要替换为当前条件吗？",
        'lib_sf_taken':      "已有同名的筛选，请使用其他名称。",
        'lib_sf_delete':     "删除筛选",
        'lib_sf_msg':        "已保存筛选: {name}",
        'lib_ex_menu':       "导出检查…",
        'lib_ex_series':     "仅导出此序列…",
        'lib_ex_title':      "导出检查",
        'lib_ex_what':       "内容",
        'lib_ex_total':      "检查 {studies} 个，序列 {series} 个，图像 {images} 张 ({size})",
        'lib_ex_kind':       "格式",
        'lib_ex_dicom':      "DICOM (DICOMDIR)",
        'lib_ex_nifti':      "NIfTI (.nii.gz)",
        'lib_ex_dicom_about': "用于通过 CD 或 U 盘交给其他医院。文件会整理成符合标准的文件夹并生成目录 (DICOMDIR)，对方的 PACS 或阅片软件可以整个文件夹读取。",
        'lib_ex_nifti_about': "用于 3D Slicer、ITK-SNAP、Python 等分析程序。序列转换为体数据文件，扫描参数保存在表格 (series.csv) 中。层间距不均匀等会导致位置不准确的序列将被跳过并列出。",
        'lib_ex_dicom_names': "文件中保留患者姓名和 ID。用于研究或教学时，请导出匿名副本。",
        'lib_ex_nifti_names': "文件中不含患者姓名，但文件夹名称含有受试者编号或患者 ID。如需隐藏 ID，请导出匿名副本。",
        'lib_ex_only':       "序列",
        'lib_ex_only_ph':    "序列名称中的词 (用逗号分隔，留空为全部)",
        'lib_ex_folder':     "文件夹名称",
        'lib_ex_folder_ph':  "留空则直接保存在该位置 (U 盘根目录)",
        'lib_ex_go':         "导出",
        'lib_ex_missing':    "所选检查中有 {n} 个因驱动器未连接而未包含。",
        'lib_ex_none':       "没有名称包含该词的序列。",
        'lib_ex_taken':      "该文件夹中已有其他文件，请使用其他名称。",
        'lib_ex_inside':     "不能导出到合集的文件夹内，请选择其他位置。",
        'lib_ex_gone':       "找不到该保存位置，请选择其他位置。",
        'lib_ex_working':    "正在导出: 图像 {done} / {total}",
        'lib_ex_done_dicom': "已导出 {n} 张图像: {path}",
        'lib_ex_done_nifti': "已生成 {n} 个 NIfTI 文件: {path}",
        'lib_ex_stopped':    "已停止导出。",
        'lib_ex_remains':    "其他程序正在使用文件，未完成的内容没有全部删除。其中含有患者图像，请手动删除。\n{path}",
        'lib_ex_died':       "上次导出检查时程序已结束，留下了未完成的文件。其中含有患者图像，请确认后删除。\n{path}",
        'lib_ex_stopped_dicom': "已停止导出，未完成的文件夹已删除。",
        'lib_ex_stopped_nifti': "已停止导出，已生成的 {n} 个文件仍保留: {path}",
        'lib_ex_space':      "磁盘空间不足，无法完成导出。\n\n需要 {need}，剩余 {free}",
        'lib_ex_error':      "无法写入保存位置，导出已停止: {error}",
        'lib_ex_failed':     "有 {failed} 个文件无法读取，未包含在内。请检查源驱动器。",
        'lib_ex_nothing':    "没有可以导出的图像。",
        'lib_ex_quit':       "正在导出检查。现在关闭程序将停止导出。仍要关闭吗？",
        'lib_ex_left_title': "未导出的图像",
        'lib_ex_left':       "以下 {n} 张图像未导出：",
        'lib_ex_look_dicom': "DICOMDIR 只能包含符合标准的文件。",
        'lib_ex_look_nifti': "跳过的序列和原因也写在 series.csv 中。",
        'lib_ex_r_unreadable': "无法读取图像",
        'lib_ex_r_noimage':  "不是图像的资料 (报告、结构等)",
        'lib_ex_r_color':    "彩色图像",
        'lib_ex_r_position': "没有位置信息 (X 线、超声、截图等)",
        'lib_ex_r_localizer': "定位像 (localizer)",
        'lib_ex_r_mosaic':   "多层拼在一张图中 (mosaic)",
        'lib_ex_r_single':   "只有一张，无法构成体数据",
        'lib_ex_r_incomplete': "各位置的图像数不同",
        'lib_ex_r_gaps':     "层间距不均匀",
        'lib_ex_r_tilt':     "机架倾斜的 CT",
        'lib_ex_r_nouid':    "没有唯一标识 (UID)",
        'lib_ex_r_private':  "厂商专用格式",
    },
}


_STYLE = """
#LibraryPage { background:#161616; }
#LibraryPage QWidget { color:#cfcfcf; font-size:15px; }
#LibraryPage QTreeWidget, #LibraryPage QTableView, #LibraryPage QListWidget,
#LibraryPage QPlainTextEdit, #LibraryPage QLineEdit {
    background:#111; border:1px solid #2a2a2a; border-radius:5px;
    selection-background-color:#004a8f; selection-color:#fff;
}
#LibraryPage QLineEdit { padding:6px 9px; }
#LibraryPage QLineEdit:focus, #LibraryPage QPlainTextEdit:focus { border-color:#4c9be8; }
#LibraryPage QTreeWidget { padding:4px 0; outline:0; }
#LibraryPage QTreeWidget::item { padding:5px 6px; }
#LibraryPage QTreeWidget::item:selected { background:#004a8f; color:#fff; }
#LibraryPage QTreeWidget::item:hover:!selected { background:#1c2733; }
#LibraryPage QTableView { gridline-color:#1c1c1c; outline:0; }
#LibraryPage QTableView::item { padding:0 8px; border-bottom:1px solid #1c1c1c; }
#LibraryPage QTableView::item:selected { background:#004a8f; color:#fff; }
#LibraryPage QHeaderView::section {
    background:#1a1a1a; color:#8a8a8a; border:none; border-bottom:1px solid #2a2a2a;
    padding:7px 8px; font-size:13px; font-weight:600;
}
#LibraryPage QListWidget { outline:0; padding:6px; }
#LibraryPage QListWidget::item { color:#a8a8a8; font-size:13px; border-radius:4px; padding:2px; }
#LibraryPage QListWidget::item:selected { background:#004a8f; color:#fff; }
#LibraryPage QPushButton {
    background:#1d1d1d; border:1px solid #333; border-radius:5px; padding:5px 12px;
}
#LibraryPage QPushButton:hover { background:#2a2a2a; }
#LibraryPage QPushButton:disabled { color:#5a5a5a; border-color:#262626; }
#LibraryPage QPushButton[chip="true"] { border-radius:6px; padding:4px 12px; color:#8a8a8a; }
#LibraryPage QPushButton[chip="true"]:checked { border-color:#4c9be8; color:#4c9be8; background:#12202e; }
#LibraryPage QPushButton#primary { background:#004a8f; border-color:#004a8f; color:#fff; }
#LibraryPage QPushButton#primary:hover { background:#0a5aa6; }
#LibraryPage QPushButton#primary:disabled { background:#1d2a38; border-color:#1d2a38; color:#5a6a7a; }
#LibraryPage QPushButton#star:checked { color:#e8c14c; border-color:#8a7430; background:#2a2412; }
#LibraryPage QLabel#section { color:#8a8a8a; font-size:13px; font-weight:600; }
#LibraryPage QLabel#dim { color:#8a8a8a; font-size:13px; }
#LibraryPage QLabel#title { color:#f0f0f0; font-size:17px; font-weight:600; }
#LibraryPage QLabel#bigdim { color:#7a7a7a; font-size:17px; }
#LibraryPage QFrame#pane { background:#111; border:1px solid #2a2a2a; border-radius:5px; }
#LibraryPage QScrollArea, #LibraryPage QWidget#fields { background:transparent; border:none; }
#LibraryPage QComboBox {
    background:#111; border:1px solid #2a2a2a; border-radius:5px; padding:6px 9px;
}
#LibraryPage QComboBox:focus { border-color:#4c9be8; }
#LibraryPage QComboBox QAbstractItemView {
    background:#1a1a1a; border:1px solid #333; selection-background-color:#004a8f;
}
#LibraryPage QLineEdit:disabled, #LibraryPage QPlainTextEdit:disabled,
#LibraryPage QComboBox:disabled { background:#161616; color:#5a5a5a; }
#LibraryPage QSplitter::handle { background:transparent; height:8px; }
"""


def as_image(raw):
    """(width, height, bytes) -> QImage: three bytes per pixel (RGB) or one (grey)."""
    w, h, data = raw
    colour = len(data) == 3 * w * h
    image = QImage(data, w, h, w * (3 if colour else 1),
                   QImage.Format.Format_RGB888 if colour else QImage.Format.Format_Grayscale8)
    return image.copy()                     # QImage does not keep the bytes alive


def _natural_key(text):
    """Sort key that puts 'Case 2' before 'Case 10'."""
    return [(0, int(t), '') if t.isdigit() else (1, 0, t.casefold())
            for t in re.split(r'(\d+)', text) if t]


class _DirNode:
    """A folder in the source tree.  A class rather than a dict: Qt would copy
    a dict (and everything below it) when it is stored on a tree item."""
    __slots__ = ('n', 'own', 'kids')

    def __init__(self):
        self.n = 0          # studies in this folder and below
        self.own = 0        # studies in this very folder
        self.kids = {}      # name -> _DirNode


def _dir_tree(rows, root_id):
    """The folders below a registered folder that hold studies.  Folders
    below a study (its series) are not listed."""
    top = _DirNode()
    for r in rows:
        sub = r['subdirs'].get(root_id)
        if sub is None:
            continue
        node = top
        node.n += 1
        if sub:
            for part in sub.split('/'):
                nxt = node.kids.get(part)
                if nxt is None:
                    nxt = node.kids[part] = _DirNode()
                node = nxt
                node.n += 1
        node.own += 1
    return top


def _dir_children(node, prefix):
    """(name, path, node) for the folders directly below, in natural order."""
    return [(name, f"{prefix}/{name}" if prefix else name, node.kids[name])
            for name in sorted(node.kids, key=_natural_key)]


def _fmt_day(d8):
    return f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}" if len(d8) == 8 else ''


def _to_day(d8):
    try:
        return datetime.strptime(d8, '%Y%m%d').date()
    except Exception:
        return None


def _fmt_bytes(n):
    for unit in ('B', 'KB', 'MB'):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _some(paths):
    """Paths for a message box, which should not outgrow the screen."""
    more = len(paths) - 5
    return '\n'.join(paths[:5]) + (f'\n… (+{more:,})' if more > 0 else '')


def _field_text(tr, fields, field):
    """What was entered in a field, as it is shown: choices in the user's
    language, and with 'excluded' the reason."""
    text = _choice_text(tr, field, fields.get(field, ''))
    if field == 'decision' and fields.get(field) == 'exclude' and fields.get('reason'):
        return f"{text}: {fields['reason']}"
    return text


def _choice_text(tr, field, text):
    kind = hvc.FIELD_KINDS.get(field)
    return tr(f'lib_v_{text}') if isinstance(kind, tuple) and text in kind else text


def _to_recycle_bin(path):
    """-> whether it worked.  Where there is no recycle bin (network drives)
    Windows would delete for good; Qt refuses instead, and the file stays."""
    ok = QFile.moveToTrash(path)
    return bool(ok[0] if isinstance(ok, tuple) else ok)


def _default_collection_home():
    """Documents, unless it is synced with a cloud service (Windows likes to
    put it inside OneDrive): then the user's own folder."""
    docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    if not docs or hvc.synced_folder(docs):
        docs = os.path.expanduser('~')
    return os.path.join(os.path.normpath(docs), _COLLECTIONS_DIR)


def _status_pixmaps():
    """Dot (blue = unread, amber = in progress, green ring = done), plus a star."""
    out = {}
    for status in (STATUS_UNREAD, STATUS_ACTIVE, STATUS_DONE):
        for flagged in (False, True):
            pm = QPixmap(84, 36)
            pm.setDevicePixelRatio(2.0)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if status == STATUS_DONE:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor('#4caf70'), 1.6))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor('#4c9be8' if status == STATUS_UNREAD else '#e0a030'))
            p.drawEllipse(QRectF(5, 4, 10, 10))
            if flagged:
                f = p.font()
                f.setPixelSize(14)
                p.setFont(f)
                p.setPen(QColor('#e8c14c'))
                p.drawText(QRectF(20, 0, 20, 18), Qt.AlignmentFlag.AlignCenter, '★')
            p.end()
            out[(status, flagged)] = pm
    return out


class _ElideLabel(QLabel):
    """Text that is cut with an ellipsis instead of widening the pane; each
    line is fitted on its own and the full text is the tooltip."""

    def __init__(self, mode=Qt.TextElideMode.ElideRight, parent=None):
        super().__init__(parent)
        self._full = ''
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def setText(self, text):
        self._full = text or ''
        self._refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refit()

    def _refit(self):
        fm = self.fontMetrics()
        width = max(8, self.width() - 2)
        shown = '\n'.join(fm.elidedText(line, self._mode, width)
                          for line in self._full.split('\n'))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else '')


# ─────────────────────────────────────────────────────────────
#  Background indexing
# ─────────────────────────────────────────────────────────────
class LibraryScanner(QObject):
    """Scans queued folders one after another on a worker thread."""
    progress  = pyqtSignal(int, int, int)    # root id, done, total (0 = listing files)
    changed   = pyqtSignal()                 # the study list changed
    root_done = pyqtSignal(int, dict)        # root id, scan_root() result
    idle      = pyqtSignal()

    def __init__(self, library, get_executor=None, discard_executor=None, parent=None):
        super().__init__(parent)
        self._library = library
        self._get_executor = get_executor
        self._discard_executor = discard_executor
        self._queue = deque()
        self._lock = threading.Lock()
        self._thread = None
        self._cancel = threading.Event()

    def busy(self):
        return self._thread is not None

    def enqueue(self, root_ids):
        with self._lock:
            for rid in root_ids:
                if rid not in self._queue:
                    self._queue.append(rid)
            if self._thread is None and self._queue:
                # Each run has its own stop flag: a run that was told to stop
                # must not swallow what is queued after it.
                self._cancel = threading.Event()
                self._thread = threading.Thread(target=self._run, args=(self._cancel,),
                                                name="library-scan", daemon=True)
                self._thread.start()

    def stop(self, wait=False, timeout=15.0):
        """Drop the queue and stop the scan in progress (it leaves a consistent
        partial index that the next scan completes)."""
        with self._lock:
            self._queue.clear()
            thread, self._thread = self._thread, None
            self._cancel.set()
        if wait and thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _run(self, cancel):
        me = threading.current_thread()
        try:
            try:
                self._library.refresh_online()
            except Exception:
                pass
            while True:
                with self._lock:
                    if cancel.is_set() or self._thread is not me:
                        break                  # stopped; the queue is no longer ours
                    if not self._queue:
                        self._thread = None
                        break
                    rid = self._queue.popleft()
                last = [0.0]

                def on_progress(done, total, committed, rid=rid):
                    now = time.monotonic()
                    if committed:
                        self.changed.emit()
                    if committed or done >= total or now - last[0] > 0.15:
                        last[0] = now
                        self.progress.emit(rid, done, total)

                try:
                    res = self._library.scan_root(
                        rid, progress=on_progress, cancel=cancel,
                        get_executor=self._get_executor,
                        discard_executor=self._discard_executor)
                except Exception:
                    traceback.print_exc()
                    res = {'root_id': rid, 'error': True}
                self.root_done.emit(rid, res)
        finally:
            with self._lock:
                if self._thread is me:
                    self._thread = None
                running = self._thread is not None
            self._library.close()          # this thread's connection
            if not running:
                self.idle.emit()


class CollectionCopier(QObject):
    """Copies studies into collections and exports them, one job after another,
    on a worker thread."""
    progress = pyqtSignal(int, int, int)     # collection id, files done, total
    job_done = pyqtSignal(int, dict)         # collection id, Library.copy_into() result
    exporting = pyqtSignal(int, int)         # images done, total
    exported = pyqtSignal(dict)              # Library.export_studies() result

    def __init__(self, library, get_executor=None, discard_executor=None, parent=None):
        super().__init__(parent)
        self._library = library
        self._get_executor = get_executor
        self._discard_executor = discard_executor
        self._queue = deque()                # (kind, ids of the roots it uses, work, tell, done)
        self._lock = threading.Lock()
        self._thread = None
        self._current = ('', ())
        self._cancel = threading.Event()

    def executor(self):
        """The worker processes, for what the page itself wants done."""
        if self._get_executor is None:
            raise RuntimeError("no workers")
        return self._get_executor()

    def busy(self):
        return self._thread is not None

    def busy_with(self, root_id):
        """Whether a job copies into this collection, or exports from it."""
        with self._lock:
            return any(root_id in job[1] for job in (self._current, *self._queue))

    def busy_exporting(self):
        with self._lock:
            return any(job[0] == 'export' for job in (self._current, *self._queue))

    def enqueue(self, root_id, plans, before=None):
        """Copy studies into a collection; plans from Library.copy_plan().
        before: a result to be told together with that of this job."""
        self._add('copy', {root_id}, lambda *how: self._library.copy_into(root_id, plans, *how),
                  partial(self.progress.emit, root_id),
                  lambda res: self.job_done.emit(root_id, {**res, 'before': before}))

    def export(self, kind, folder, plans):
        """Write studies to a folder; plans from Library.export_plan()."""
        about = {'kind': kind, 'folder': folder, 'skipped': []}
        self._add('export', {plan['source'] for plan in plans},
                  lambda *how: self._library.export_studies(kind, folder, plans, *how),
                  self.exporting.emit, lambda res: self.exported.emit({**about, **res}))

    def _add(self, *job):
        with self._lock:
            self._queue.append(job)
            if self._thread is None:
                self._cancel = threading.Event()
                self._thread = threading.Thread(target=self._run, args=(self._cancel,),
                                                name="collection-copy", daemon=True)
                self._thread.start()

    def stop(self, wait=False, timeout=15.0):
        """Drop what is queued and stop after the file being copied."""
        with self._lock:
            self._queue.clear()
            thread = self._thread
            self._cancel.set()
        if wait and thread is not None:
            thread.join(timeout)

    def _run(self, cancel):
        try:
            while True:
                with self._lock:
                    self._current = ('', ())
                    if not self._queue:
                        self._thread = None
                        return
                    if cancel.is_set():          # queued after a stop: a job of its own
                        cancel = self._cancel = threading.Event()
                    self._current = job = self._queue.popleft()
                _kind, _roots, work, tell, done = job
                last = [0.0]

                def on_progress(n, total, tell=tell):
                    now = time.monotonic()
                    if n >= total or now - last[0] > 0.1:
                        last[0] = now
                        tell(n, total)

                try:
                    res = work(cancel.is_set, on_progress,
                               self._get_executor, self._discard_executor)
                except Exception as exc:
                    # Type only: the text can hold a path with a patient's name.
                    res = {**hvc.new_result(), 'error': type(exc).__name__}
                done(res)
        finally:
            self._library.close()                # this thread's connection


# ─────────────────────────────────────────────────────────────
#  Study table
# ─────────────────────────────────────────────────────────────
def _all_text(row):
    return row['blob']


class _Header(QHeaderView):
    """The titles of the list.  The sorted column has its arrow above the title:
    next to it, it covers the last letter of a title that just fits."""

    dragged = pyqtSignal()       # the user is giving a column a width; before anything is painted

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)

    def title_width(self, section):
        """The width in which the whole title is seen."""
        self.ensurePolished()
        font = QFont(self.font())
        font.setPixelSize(13)                      # as in the style sheet
        font.setWeight(QFont.Weight.DemiBold)
        title = self.model().headerData(section, Qt.Orientation.Horizontal) or ''
        return math.ceil(QFontMetricsF(font).horizontalAdvance(title)) + 2 * 8 + 2

    def initStyleOptionForIndex(self, option, section):
        super().initStyleOptionForIndex(option, section)
        option.sortIndicator = QStyleOptionHeader.SortIndicator.None_

    def paintSection(self, painter, rect, section):
        super().paintSection(painter, rect, section)
        if not self.isSortIndicatorShown() or section != self.sortIndicatorSection():
            return
        x, up = rect.center().x() + 0.5, self.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        tip, base = (rect.top() + y for y in ((2, 6) if up else (6, 2)))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#cfcfcf'))
        painter.drawPolygon(QPolygonF([QPointF(x - 5, base), QPointF(x + 5, base), QPointF(x, tip)]))
        painter.restore()

    def mouseMoveEvent(self, ev):
        super().mouseMoveEvent(ev)
        if ev.buttons() & Qt.MouseButton.LeftButton:
            self.dragged.emit()


class _StudyModel(QAbstractTableModel):
    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.rows = []
        self.collection = None         # the one whose fields are in the columns for them
        self._index = {}
        self._pix = _status_pixmaps()
        self._bold = QFont()
        self._bold.setBold(True)

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self._index = {r['study_uid']: i for i, r in enumerate(rows)}
        self.endResetModel()

    def row_of(self, study_uid):
        return self._index.get(study_uid, -1)

    def touch(self, i):
        self.dataChanged.emit(self.index(i, 0), self.index(i, len(_COL_KEYS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_COL_KEYS)

    # dragging studies onto a collection
    def flags(self, index):
        f = super().flags(index)
        return f | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else f

    def mimeTypes(self):
        return [_STUDIES_MIME]

    def mimeData(self, indexes):
        md = QMimeData()
        uids = dict.fromkeys(self.rows[i.row()]['study_uid'] for i in indexes)
        md.setData(_STUDIES_MIME, '\n'.join(uids).encode('utf-8'))
        return md

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            key = _COL_KEYS[section]
            return self._tr(key) if key else ''
        if (orientation == Qt.Orientation.Horizontal
                and role == Qt.ItemDataRole.TextAlignmentRole):
            if section == C_COUNTS:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        c = index.column()
        if c in _COL_FIELDS:
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
                return self._field(r, c) or None
            if role == Qt.ItemDataRole.ForegroundRole and r['online']:
                return None
        if role == Qt.ItemDataRole.DisplayRole:
            return (None, r['patient_name'] or '—', r['patient_id'], r['sexage'],
                    r['date_fmt'], r['mod_text'], r['description'], r['counts'],
                    r['comment_line'], r['loc_text'])[c]
        if role == Qt.ItemDataRole.DecorationRole and c == C_STATUS:
            return self._pix[(r['status'], r['flagged'])]
        if role == Qt.ItemDataRole.ForegroundRole:
            if not r['online']:
                return QBrush(QColor('#6a6a6a'))
            if c == C_PATIENT and r['status'] == STATUS_UNREAD:
                return QBrush(QColor('#ffffff'))
            if c in (C_COUNTS, C_LOC, C_ID, C_SEXAGE):
                return QBrush(QColor('#9a9a9a'))
            return None
        if role == Qt.ItemDataRole.FontRole:
            if c == C_PATIENT and r['status'] == STATUS_UNREAD:
                return self._bold
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if c == C_COUNTS:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            if c == C_STATUS:
                return self._tr(_STATUS_KEYS[r['status']])
            if c == C_MEMO:
                tip = '\n'.join(x for x in (r['comment'], r['tags']) if x)
                return tip or None
            if c == C_LOC:
                return r['loc_tip']
            if c == C_DESC:
                return r['description'] or None
        return None

    def _field(self, r, c):
        return _field_text(self._tr, r['fields'].get(self.collection, {}), _COL_FIELDS[c])

    def sort_key(self, i, c):
        r = self.rows[i]
        if c in _COL_FIELDS:
            kind, text = hvc.FIELD_KINDS[_COL_FIELDS[c]], self._field(r, c)
            if isinstance(kind, tuple):          # basic, intermediate, advanced; not A to Z
                word = r['fields'].get(self.collection, {}).get(_COL_FIELDS[c])
                return [(kind.index(word) if word in kind else -1, 0, text.casefold())]
            return _natural_key(text)            # S-2 before S-10
        if c == C_STATUS:
            return (r['status'], not r['flagged'])
        if c == C_PATIENT:
            return r['patient_name'].casefold()
        if c == C_ID:
            return r['patient_id'].casefold()
        if c == C_SEXAGE:
            return (r['sex'], r['age'].zfill(4))
        if c == C_DATE:
            return r['study_date'] + r['study_time']
        if c == C_MOD:
            return r['mod_text']
        if c == C_DESC:
            return r['description'].casefold()
        if c == C_COUNTS:
            return r['n_images']
        if c == C_MEMO:
            return r['comment_line'].casefold()
        return r['loc_text'].casefold()


class _StudyProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = ('quick', 'all')
        self.days = None           # None = any date; n = within the last n days
        self.mods = set()
        self.tokens = []
        self.text_of = _all_text   # of a row: what a search goes through

    @staticmethod
    def in_view(row, view, today):
        kind, key = view[0], view[1]
        if kind == 'root':
            return any(rid == key for rid, _n in row['locations'])
        if kind == 'dir':                      # ('dir', root id, 'sub/folder')
            sub = row['subdirs'].get(key)
            return sub is not None and (sub == view[2] or sub.startswith(view[2] + '/'))
        if key == 'today':
            return row['day'] == today
        if key == '7d':
            return row['day'] is not None and row['day'] >= today - timedelta(days=6)
        if key == 'unread':
            return row['status'] == STATUS_UNREAD and not row['anonymous']
        if key == 'flagged':
            return row['flagged']
        return True

    @classmethod
    def matches(cls, row, today, view, days, mods, tokens, text_of):
        if not cls.in_view(row, view, today):
            return False
        if days is not None:
            if row['day'] is None or row['day'] < today - timedelta(days=days - 1):
                return False
        if mods and not (mods & row['mod_set']):
            return False
        if not tokens:
            return True
        text = text_of(row)
        return all(t in text for t in tokens)

    def filterAcceptsRow(self, source_row, source_parent):
        return self.matches(self.sourceModel().rows[source_row], date.today(), self.view,
                            self.days, self.mods, self.tokens, self.text_of)

    def lessThan(self, left, right):
        m = self.sourceModel()
        return m.sort_key(left.row(), left.column()) < m.sort_key(right.row(), right.column())


class _SourceTree(QTreeWidget):
    """The list on the left.  Studies can be dropped on its collections;
    folders dropped from Explorer are left to the page."""
    studies_dropped = pyqtSignal(list, int)      # study UIDs, collection id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.collections = set()                 # ids of the collections listed
        self._target = None                      # the one the mouse is over
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.viewport().setAcceptDrops(True)

    def _collection_at(self, event):
        if not event.mimeData().hasFormat(_STUDIES_MIME):
            return None
        item = self.itemAt(event.position().toPoint())
        view = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        return view[1] if view and view[0] == 'root' and view[1] in self.collections else None

    def _aim(self, rid):
        if rid != self._target:
            self._target = rid
            self.viewport().update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(_STUDIES_MIME):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        rid = self._collection_at(event)
        self._aim(rid)
        if rid is None:
            event.ignore()
        else:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dragLeaveEvent(self, event):
        self._aim(None)

    def dropEvent(self, event):
        rid = self._collection_at(event)
        self._aim(None)
        if rid is None:
            event.ignore()
            return
        uids = bytes(event.mimeData().data(_STUDIES_MIME)).decode('utf-8').split('\n')
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.studies_dropped.emit([u for u in uids if u], rid)

    def drawRow(self, painter, option, index):
        # Drawn from the target's id, not kept on the item: the tree may be
        # rebuilt (a scan going on) while something is dragged over it.
        view = index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole)
        if self._target is not None and view and view[0] == 'root' and view[1] == self._target:
            painter.fillRect(option.rect, QColor('#1f4d2e'))
        super().drawRow(painter, option, index)


def _arrow_icon():
    pm = QPixmap(32, 32)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor('#9a9a9a'), 1.6))
    p.drawPolyline([QPointF(4, 6), QPointF(8, 10), QPointF(12, 6)])
    p.end()
    return QIcon(pm)


def _bookmark_icon():
    pix = QPixmap(48, 48)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor('#4c9be8'), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.drawPolygon([QPointF(x, y) for x, y in ((6.5, 4), (17.5, 4), (17.5, 20), (12, 15.5),
                                             (6.5, 20))])
    p.end()
    return QIcon(pix)


class _Combo(QComboBox):
    """Scrolling the form with the mouse over it does not change what is chosen."""

    def wheelEvent(self, event):
        event.ignore()


class _FieldsForm(QFrame):
    """The fields of the selected study in a research or teaching collection.
    With several studies selected, those that make sense for all of them.

    fill() shows what is stored; changes() is what the user changed since, until
    stored() says that it has been."""
    edited = pyqtSignal(bool)        # True: chosen, not typed, so it can be stored at once

    def __init__(self, tr, chip, parent=None):
        super().__init__(parent)
        self.setObjectName('pane')
        self._tr = tr
        self._purpose, self._no_subject, self._many = '', False, False
        self._covered = False                    # without what gives the case away
        self._changed = set()
        self._filling = False
        self._used = {}                          # field -> [button in it, words to offer]
        self.head = QLabel()
        self.head.setObjectName('section')
        self.hide_btn = chip()                   # for the page, as is the next
        self.show_btn = QPushButton()
        # Not by a click: the arrow keys go on to the next case in the list.
        self.show_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.hint = QLabel()
        self.hint.setObjectName('dim')
        self.hint.setWordWrap(True)
        body = QWidget()
        body.setObjectName('fields')
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 6, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.labels, self.editors, self._chips = {}, {}, {}
        for n, (field, kind) in enumerate(hvc.FIELD_KINDS.items()):
            label = self.labels[field] = QLabel()
            label.setObjectName('section')
            changed = lambda *_x, f=field: self._on_change(f)
            if kind == hvc.LINE:
                w = QLineEdit()
                w.textChanged.connect(changed)
                if field in _FIELDS_FOR_MANY:
                    # The same words again: a list to choose from.  Not one that
                    # comes up while typing, which gets in the way of an input
                    # method that is composing a syllable.
                    act = w.addAction(_arrow_icon(), QLineEdit.ActionPosition.TrailingPosition)
                    act.triggered.connect(lambda _on, f=field: self._offer(f))
                    self._used[field] = [act, []]
            elif kind == hvc.TEXT:
                w = QPlainTextEdit()
                w.setTabChangesFocus(True)
                w.setMinimumHeight(64)
                w.textChanged.connect(changed)
            elif len(kind) <= 3:
                w = QWidget()
                w.setObjectName('fields')
                row = QHBoxLayout(w)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(6)
                self._chips[field] = {}
                for word in kind:
                    b = self._chips[field][word] = chip()
                    b.clicked.connect(lambda on, f=field, x=word: self._on_chip(f, x, on))
                    row.addWidget(b)
                row.addStretch(1)
            else:
                w = _Combo()
                w.addItem('—', '')
                for word in kind:
                    w.addItem('', word)
                w.activated.connect(changed)
            self.editors[field] = w
            top = Qt.AlignmentFlag.AlignTop if kind == hvc.TEXT else Qt.AlignmentFlag(0)
            grid.addWidget(label, n, 0, top)
            grid.addWidget(w, n, 1)
        grid.setRowStretch(len(self.editors), 0)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 6, 12)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 6, 0)
        head.addWidget(self.head, 1)
        head.addWidget(self.hide_btn)
        outer.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(self.show_btn, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addWidget(self.hint)
        self._spare = (grid, len(self.editors))

    def hasHeightForWidth(self):
        return False         # it scrolls; with the wrapped hint it would claim room for all of it

    def retranslate(self):
        tr = self._tr
        for field, label in self.labels.items():
            label.setText(tr(f'lib_f_{field}'))
        for field, chips in self._chips.items():
            for word, b in chips.items():
                b.setText(tr(f'lib_v_{word}'))
        combo = self.editors['category']
        for i in range(1, combo.count()):
            combo.setItemText(i, tr(f'lib_v_{combo.itemData(i)}'))
        self.hint.setText(tr('lib_f_private'))
        self.hide_btn.setText(tr('lib_q_hide'))
        self.hide_btn.setToolTip(tr('lib_q_tip'))
        self.show_btn.setText(tr('lib_q_show' if self._covered else 'lib_q_cover'))
        if self._purpose:
            self.head.setText(tr(f'lib_f_head_{self._purpose}'))

    def needed_width(self):
        """The least it can do with, for the fields of either purpose."""
        edge = self.layout().contentsMargins()
        self.head.ensurePolished()
        head = (self.head.fontMetrics().horizontalAdvance(self._tr('lib_f_head_teaching')) + 10
                + self.hide_btn.sizeHint().width())
        fields = (max(w.sizeHint().width() for w in self.labels.values()) + 10
                  + max(w.minimumSizeHint().width() for w in self.editors.values())
                  + self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent))
        return max(head, fields) + 6 + edge.left() + edge.right() + 8      # borders

    def set_up(self, purpose, anonymous, hiding):
        """Get ready for the fields of this purpose, which cover() shows then.
        De-identified copies have a number for their patient already.  hiding:
        diagnoses are hidden."""
        self._purpose, self._no_subject = purpose, anonymous
        self.head.setText(self._tr(f'lib_f_head_{purpose}'))
        self.hint.setVisible(anonymous)
        self.hide_btn.setVisible(purpose == 'teaching')
        self.hide_btn.setChecked(hiding)
        self.show_btn.setVisible(hiding)
        grid, last = self._spare             # where nothing grows, the space goes below
        grid.setRowStretch(last, 0 if hvc.TEXT in hvc.FIELDS[purpose].values() else 1)

    def cover(self, on):
        """Show the fields: without what gives the case away, or all."""
        self._covered = on
        self.show_btn.setText(self._tr('lib_q_show' if on else 'lib_q_cover'))
        for field in self.editors:
            self._show(field, field in hvc.FIELDS[self._purpose])

    def _show(self, field, on):
        if self._covered and field in _ANSWERS:
            on = False
        if field == 'subject':
            on = on and not self._no_subject
        elif field == 'reason':
            on = on and self._chips['decision']['exclude'].isChecked()
        self.labels[field].setVisible(on)
        self.editors[field].setVisible(on)
        if hvc.FIELD_KINDS[field] == hvc.TEXT:       # those that are shown share the height
            self._spare[0].setRowStretch(list(self.editors).index(field), int(on))

    def set_used(self, words):
        """{field: what was entered in it for the studies of the collection}"""
        for field, used in self._used.items():
            used[1] = words[field]
            used[0].setVisible(bool(words[field]))

    def _offer(self, field):
        menu, w = QMenu(self), self.editors[field]
        for word in self._used[field][1]:
            menu.addAction(word.replace('&', '&&')).setData(word)
        chosen = menu.exec(w.mapToGlobal(QPoint(0, w.height())))
        if chosen is not None:
            w.setText(chosen.data())

    # ── contents ──────────────────────────────────────────────
    def fill(self, studies, keep_edited=False):
        """Show the fields of these studies, [{field: text}].  keep_edited: they
        are the ones shown already, so leave alone what is being typed."""
        self._many = len(studies) > 1
        if not keep_edited:
            self._changed.clear()
        self._filling = True
        try:
            for field, w in self.editors.items():
                on = bool(studies) and (not self._many or field in _FIELDS_FOR_MANY)
                w.setEnabled(on)
                self.labels[field].setEnabled(on)
                if keep_edited and (field in self._changed or w.hasFocus()):
                    continue
                values = {s.get(field, '') for s in studies} if on else {''}
                self._set(field, values.pop() if len(values) == 1 else None)
        finally:
            self._filling = False
        self._show('reason', 'reason' in hvc.FIELDS.get(self._purpose, ()))

    def _set(self, field, text):
        """text None: not the same for all of the studies."""
        w, hint = self.editors[field], ''
        if text is None:
            text, hint = '', self._tr('lib_f_mixed')
        if field in self._chips:
            for word, b in self._chips[field].items():
                b.setChecked(word == text)
        elif isinstance(w, QComboBox):
            i = w.findData(text)
            w.setPlaceholderText(hint or text)       # a word this version does not know
            w.setCurrentIndex(-1 if hint else i)
        elif isinstance(w, QPlainTextEdit):
            if w.toPlainText() != text:
                w.setPlainText(text)
        else:
            example = f'lib_fp_{field}'
            w.setPlaceholderText(hint or (self._tr(example) if example in STRINGS['en'] else ''))
            if w.text() != text:
                w.setText(text)
                w.setCursorPosition(0)

    def _get(self, field):
        w = self.editors[field]
        if field in self._chips:
            return next((x for x, b in self._chips[field].items() if b.isChecked()), '')
        if isinstance(w, QComboBox):
            return w.currentData() or ''
        return (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()).strip()

    def changes(self):
        return {field: self._get(field) for field in self._changed}

    def stored(self):
        self._changed.clear()

    def _on_change(self, field):
        if not self._filling:
            self._changed.add(field)
            self.edited.emit(isinstance(hvc.FIELD_KINDS[field], tuple))

    def _on_chip(self, field, word, on):
        for other, b in self._chips[field].items():      # one at most: a click takes it back
            b.setChecked(on and other == word)
        if field == 'decision':
            self._show('reason', True)
        self._on_change(field)


class _FormDialog(QDialog):
    """A form that makes a folder somewhere: self.home is where."""

    def __init__(self, tr, title, home, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.home = home
        self.setWindowTitle(title)
        self.setMinimumWidth(640)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(18, 16, 18, 16)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(10)
        self._grid.setColumnStretch(1, 1)

    def _add_place(self, line):
        self.where = _ElideLabel(Qt.TextElideMode.ElideMiddle)
        change = QPushButton(self._tr('lib_cl_change'))
        change.setAutoDefault(False)
        change.clicked.connect(self._change)
        self._grid.addWidget(QLabel(self._tr('lib_cl_where')), line, 0)
        self._grid.addWidget(self.where, line, 1)
        self._grid.addWidget(change, line, 2)

    def _add_text(self, line, column=0, color=''):
        """A place for a text that wraps."""
        label = QLabel()
        label.setWordWrap(True)
        if color:
            label.setStyleSheet(f"color:{color};")
        else:
            label.setObjectName('dim')
        self._grid.addWidget(label, line, column, 1, 3 - column)
        return label

    def _add_choice(self, line, *texts):
        """Buttons of which one is down."""
        group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(8)
        for text in texts:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setProperty('chip', True)
            group.addButton(b)
            row.addWidget(b)
        row.addStretch(1)
        self._grid.addLayout(row, line, 1, 1, 2)
        return group.buttons()

    def _add_buttons(self, line, text):
        """'Cancel', and self.ok, which says what is going to happen."""
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        cancel = QPushButton(self._tr('lib_cl_cancel'))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton(text)
        self.ok.setObjectName('primary')
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        self._grid.addLayout(row, line, 0, 1, 3)

    def _check(self):
        """Something was changed: show what follows from it."""
        raise NotImplementedError

    def _fit(self):
        """As tall as the wrapped texts need: a dialog does not follow them."""
        self.layout().activate()
        self.resize(self.width(), max(self.layout().totalHeightForWidth(self.width()),
                                      self.minimumSizeHint().height()))

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()                         # the fonts are only known now

    def _change(self):
        start = self.home
        while not os.path.isdir(start) and os.path.dirname(start) != start:
            start = os.path.dirname(start)
        path = QFileDialog.getExistingDirectory(self, self._tr('lib_cl_where'), start)
        if path:
            self.home = os.path.normpath(path)
            self._check()


class _NewCollectionDialog(_FormDialog):
    """Name, place and purpose of a new collection, and whether its copies are
    de-identified.  create(name, home, None or (prefix, what happens to dates),
    purpose) -> '' or what is wrong, in which case the dialog stays open.
    lost: the place used last time, when `home` stands in for it.
    entered: the purposes for which the studies to be copied have something in
    their fields that would go along."""

    def __init__(self, tr, home, create, parent=None, name='', anonymous=False, lost='',
                 purpose='general', entered=()):
        super().__init__(tr, tr('lib_cl_title'), home, parent)
        self._create, self._entered = create, entered
        self._stand_in = (home, lost)
        grid = self._grid
        self.name = QLineEdit(name)
        self.name.setPlaceholderText(tr('lib_cl_name_ph'))
        self.name.setMaxLength(80)
        grid.addWidget(QLabel(tr('lib_cl_name')), 0, 0)
        grid.addWidget(self.name, 0, 1, 1, 2)
        self._add_place(1)

        self.purposes = dict(zip(hvc.PURPOSES, self._add_choice(
            2, *(tr(f'lib_pp_{p}') for p in hvc.PURPOSES))))
        self.purposes[purpose if purpose in self.purposes else 'general'].setChecked(True)
        grid.addWidget(QLabel(tr('lib_cl_purpose')), 2, 0)
        self.about_purpose = self._add_text(3, 1)
        plain, self.anonymous = self._add_choice(4, tr('lib_an_plain'), tr('lib_an_make'))
        (self.anonymous if anonymous else plain).setChecked(True)
        grid.addWidget(QLabel(tr('lib_an_copies')), 4, 0)
        self.prefix = QLineEdit()
        self.prefix.setMaxLength(12)
        self.prefix.setFixedWidth(130)
        self._own_prefix = False            # typed by the user, not taken from the name
        self.example = QLabel()
        self.example.setObjectName('dim')
        numbers = QHBoxLayout()
        numbers.setSpacing(10)
        numbers.addWidget(self.prefix)
        numbers.addWidget(self.example, 1)
        grid.addLayout(numbers, 5, 1, 1, 2)
        shift, self.no_dates = self._add_choice(6, tr('lib_an_shift'), tr('lib_an_remove'))
        shift.setChecked(True)
        self.about_dates = self._add_text(7, 1)
        labels = [QLabel(tr('lib_an_prefix')), QLabel(tr('lib_an_dates'))]
        grid.addWidget(labels[0], 5, 0)
        grid.addWidget(labels[1], 6, 0)
        self._only_anonymous = labels + [self.prefix, self.example, shift, self.no_dates,
                                         self.about_dates]
        self.about = self._add_text(8)
        self.problem = self._add_text(9, color='#e8a23c')
        self._add_buttons(10, tr('lib_cl_create'))
        self.name.textChanged.connect(self._check)
        self.prefix.textEdited.connect(self._on_prefix)
        self.anonymous.toggled.connect(self._check)
        self.no_dates.toggled.connect(self._check)
        for b in self.purposes.values():
            b.toggled.connect(self._check)
        self._check()

    def _on_prefix(self, text):
        self._own_prefix = bool(text)
        self._check()

    def _check(self):
        tr = self._tr
        self.where.setText(self.home)
        anonymous = self.anonymous.isChecked()
        for w in self._only_anonymous:
            w.setVisible(anonymous)
        self.about.setText(tr('lib_an_about' if anonymous else 'lib_cl_about') + (
            '\n\n' + tr('lib_an_carry') if anonymous and self._purpose() in self._entered else ''))
        self.about_purpose.setText(tr(f'lib_pp_{self._purpose()}_about'))
        self.about_dates.setText(tr('lib_an_remove_about' if self.no_dates.isChecked()
                                    else 'lib_an_shift_about'))
        if not self._own_prefix:            # 'HCC LI-RADS cases' -> HCC
            word = re.search(r'[A-Za-z][A-Za-z0-9]*', self.name.text())
            self.prefix.setText(anon_prefix(word[0] if word else 'CASE')[:8])
        code = anon_prefix(self.prefix.text())
        self.example.setText(tr('lib_an_prefix_eg').format(code=code) if code
                             else tr('lib_an_prefix_bad'))
        self.ok.setEnabled(bool(hvc.collection_dir_name(self.name.text())
                                and (code or not anonymous)))
        home, lost = self._stand_in
        self.problem.setText('\n'.join(
            ([tr('lib_cl_moved').format(path=lost)] if lost and self.home == home else [])
            + ([tr('lib_cl_synced')] if hvc.synced_folder(self.home) else [])))
        self._fit()

    def _purpose(self):
        return next((p for p, b in self.purposes.items() if b.isChecked()), 'general')

    def accept(self):
        if not self.ok.isEnabled():
            return
        anon = ((anon_prefix(self.prefix.text()),
                 hva.REMOVE if self.no_dates.isChecked() else hva.SHIFT)
                if self.anonymous.isChecked() else None)
        problem = self._create(self.name.text().strip(), self.home, anon, self._purpose())
        if problem:
            self.problem.setText(problem)
        else:
            super().accept()


class _ExportDialog(_FormDialog):
    """Which series of some studies to write where, and as what.
    names: whether they say who the patients are.
    missing: how many studies that were chosen cannot be had.
    name_for(kind, home) -> a name for the folder, for when none is typed.
    inside(folder) -> whether it is in a collection.
    go(kind, folder, plans) is called at the end."""

    def __init__(self, tr, plans, home, kind, names, missing, name_for, inside, go, parent=None):
        super().__init__(tr, tr('lib_ex_title'), home, parent)
        self._plans, self._names, self._name_for = plans, names, name_for
        self._missing = missing
        self._inside, self._go = inside, go
        grid = self._grid
        self.total = QLabel()
        grid.addWidget(QLabel(tr('lib_ex_what')), 0, 0)
        grid.addWidget(self.total, 0, 1, 1, 2)
        self.only = QLineEdit()
        self.only.setPlaceholderText(tr('lib_ex_only_ph'))
        only = QLabel(tr('lib_ex_only'))
        grid.addWidget(only, 1, 0)
        grid.addWidget(self.only, 1, 1, 1, 2)
        if hve.totals(plans)[1] < 2:              # nothing to choose from
            only.hide()
            self.only.hide()
        self.kinds = dict(zip(hve.KINDS, self._add_choice(
            2, *(tr(f'lib_ex_{k}') for k in hve.KINDS))))
        self.kinds[kind if kind in self.kinds else hve.DICOM].setChecked(True)
        grid.addWidget(QLabel(tr('lib_ex_kind')), 2, 0)
        self.about = self._add_text(3, 1)
        self._add_place(4)
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr('lib_ex_folder_ph'))
        self.name.setMaxLength(80)
        self._own_name = False                    # typed by the user
        grid.addWidget(QLabel(tr('lib_ex_folder')), 5, 0)
        grid.addWidget(self.name, 5, 1, 1, 2)
        self.about_names = self._add_text(6)
        self.problem = self._add_text(7, color='#e8a23c')
        self._add_buttons(8, tr('lib_ex_go'))
        self.only.textChanged.connect(self._check)
        self.name.textEdited.connect(self._on_name)
        self.kinds[hve.DICOM].toggled.connect(self._check)
        self._check()

    def _on_name(self, _text):
        self._own_name = True
        self._check()

    def kind(self):
        return next(k for k, b in self.kinds.items() if b.isChecked())

    def folder(self):
        name = self.name.text().strip()
        return os.path.join(self.home, hvc.safe_name(name, 80)) if name else self.home

    def _check(self):
        tr, kind = self._tr, self.kind()
        self._chosen = hve.only(self._plans, self.only.text())
        studies, series, images, size = hve.totals(self._chosen)
        self.total.setText(tr('lib_ex_total').format(
            studies=f"{studies:,}", series=f"{series:,}", images=f"{images:,}",
            size=_fmt_bytes(size)))
        self.about.setText(tr(f'lib_ex_{kind}_about'))
        self.about_names.setText(tr(f'lib_ex_{kind}_names') if self._names else '')
        self.about_names.setVisible(self._names)
        self.where.setText(self.home)
        if not self._own_name:
            self.name.setText(self._name_for(kind, self.home))
        folder, problem = self.folder(), ''
        try:
            if not self._chosen:
                problem = 'lib_ex_none'
            elif not os.path.isdir(self.home):
                problem = 'lib_ex_gone'
            elif self._inside(folder):
                problem = 'lib_ex_inside'
            elif hve.in_the_way(folder, kind):
                problem = 'lib_ex_taken'
        except OSError:                           # not to be looked into
            problem = 'lib_ex_gone'
        self.ok.setEnabled(not problem)
        if not problem and self._names and hvc.synced_folder(folder):
            problem = 'lib_cl_synced'             # a warning
        self.problem.setText('\n'.join(
            ([tr('lib_ex_missing').format(n=f"{self._missing:,}")] if self._missing else [])
            + ([tr(problem)] if problem else [])))
        self._fit()

    def accept(self):
        self._check()                             # the disk may have changed
        if self.ok.isEnabled():
            super().accept()
            self._go(self.kind(), self.folder(), self._chosen)


class _LeftOutDialog(QDialog):
    """What did not go into a de-identified collection or an export, and why:
    one table for images, one for entered texts, or both.
    parts: [(title, texts above, column names, column widths, rows, text below)]
    reveal: (text of a button, what it does)"""

    def __init__(self, parts, parent=None, reveal=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(' · '.join(part[0] for part in parts))
        self.resize(920, 460 if len(parts) == 1 else 680)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        self.lists = []
        for _title, above, names, widths, rows, below in parts:
            if self.lists:
                box.addSpacing(10)
            for text in above:
                box.addWidget(self._label(text))
            table = QTreeWidget()
            table.setHeaderLabels(names)
            table.setRootIsDecorated(False)
            table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            for row in rows:
                item = QTreeWidgetItem(table, list(row))
                for c, text in enumerate(row):
                    item.setToolTip(c, text)
            for c, width in enumerate(widths):
                table.setColumnWidth(c, width)
            box.addWidget(table, 1)
            box.addWidget(self._label(below))
            self.lists.append(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        if reveal:
            b = buttons.addButton(reveal[0], QDialogButtonBox.ButtonRole.ActionRole)
            b.setAutoDefault(False)
            b.clicked.connect(reveal[1])
        box.addWidget(buttons)

    @staticmethod
    def _label(text):
        label = QLabel(text)
        label.setWordWrap(True)
        return label


# ─────────────────────────────────────────────────────────────
#  The page
# ─────────────────────────────────────────────────────────────
class LibraryPage(QWidget):
    open_files = pyqtSignal(list, str, str)   # file paths, cache key, series uid to show first
    message    = pyqtSignal(str)              # for the main window's status bar
    # Studies about to go to the recycle bin: (their cache keys, a list that
    # takes the futures of reads still under way)
    copies_leaving = pyqtSignal(object, object)
    hiding_changed = pyqtSignal()             # ask hides_diagnosis() again
    _thumb_ready = pyqtSignal(int, str, object)

    def __init__(self, library, tr, thumbs_dir, get_executor=None,
                 discard_executor=None, log=None, parent=None, export_dir=None):
        super().__init__(parent)
        self._export_dir = str(export_dir) if export_dir else ''   # where Export starts: the program's folder
        self._log = log or (lambda _msg: None)
        self.setObjectName('LibraryPage')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self._library = library
        self._tr = tr
        self._thumbs_dir = str(thumbs_dir)
        self._roots = {}                   # id -> root dict
        self._view = ('quick', 'all')      # or ('root', id) / ('dir', id, 'sub/folder')
        self._expanded = set()             # folder views whose subfolders are shown
        self._filters = []                 # Library.filters()
        self._applied = None               # name of the saved filter the list shows
        self._last_filter = ''             # ...or did, before something was changed
        self._setting = False              # search box and buttons being set by code
        self._detail_uid = None            # study the detail pane is showing
        self._series_sig = None            # what the series strip is showing
        self._fields_of = None             # (collection id, study UIDs) the fields are shown of
        self._arranged = None              # see _arrange()
        self._hiding = frozenset()         # teaching collections whose diagnoses are hidden
        self._answer_shown = False         # but for the selected study
        self._filling = False              # detail widgets being set by code
        self._thumb_gen = 0
        self._thumb_jobs = []
        self._thumb_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lib-thumb")
        self._thumb_ready.connect(self._on_thumb_ready)

        self.scanner = LibraryScanner(library, get_executor, discard_executor, self)
        self.scanner.progress.connect(self._on_scan_progress)
        self.scanner.changed.connect(self.reload)
        self.scanner.root_done.connect(self._on_root_done)
        self.scanner.idle.connect(self._on_scan_idle)
        self.copier = CollectionCopier(library, get_executor, discard_executor, self)
        self.copier.progress.connect(self._on_copy_progress)
        self.copier.job_done.connect(self._on_copied)
        self.copier.exporting.connect(self._on_export_progress)
        self.copier.exported.connect(self._on_exported)
        self._scan_text = self._copy_text = ''
        self._after_copy = set()           # collections whose next scan only follows a copy
        self._trash = _to_recycle_bin
        # collection.json follows what is entered here, a moment later and off
        # the GUI thread: a collection may be on a slow drive.
        self._unsaved = set()
        self._sync_thread = None
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(1200)
        self._sync_timer.timeout.connect(self._sync_collections)

        self._build()
        self.setStyleSheet(_STYLE)
        self.retranslate()
        threading.Thread(target=self._trim_thumbs, name="lib-thumb-trim", daemon=True).start()

    # ── construction ──────────────────────────────────────────
    def _build(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)

        # sources
        side = QVBoxLayout()
        side.setSpacing(8)
        self.tree = _SourceTree()
        self.tree.studies_dropped.connect(self.add_to_collection)
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)    # the two section headers have no arrow
        self.tree.setIndentation(16)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.itemExpanded.connect(self._on_source_expanded)
        self.tree.itemCollapsed.connect(self._on_source_collapsed)
        self.tree.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._source_menu)
        self.tree.currentItemChanged.connect(self._on_source_changed)
        side.addWidget(self.tree, 1)

        self.scan_label = QLabel()
        self.scan_label.setObjectName('dim')
        self.scan_label.setWordWrap(True)
        self.stop_btn = QPushButton()
        self.stop_btn.clicked.connect(self._stop_work)
        scan_row = QHBoxLayout()
        scan_row.addWidget(self.scan_label, 1)
        scan_row.addWidget(self.stop_btn)
        self.scan_box = QWidget()
        self.scan_box.setLayout(scan_row)
        scan_row.setContentsMargins(0, 0, 0, 0)
        self.scan_box.hide()
        side.addWidget(self.scan_box)

        self.new_btn = QPushButton()
        self.new_btn.clicked.connect(lambda: self.new_collection_dialog())
        side.addWidget(self.new_btn)
        self.add_btn = QPushButton()
        self.add_btn.clicked.connect(self.add_folder_dialog)
        self.more_btn = QPushButton("⋯")
        self.more_btn.setFixedWidth(44)
        self.more_btn.clicked.connect(self._more_menu)
        row = QHBoxLayout()
        row.addWidget(self.add_btn, 1)
        row.addWidget(self.more_btn)
        side.addLayout(row)
        self._side = QWidget()
        self._side.setLayout(side)
        side.setContentsMargins(0, 0, 0, 0)
        self._side.setFixedWidth(270)
        outer.addWidget(self._side)

        # filters
        main = QVBoxLayout()
        main.setSpacing(10)
        bar = self._bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        self.save_act = self.search.addAction(
            _bookmark_icon(), QLineEdit.ActionPosition.TrailingPosition)
        self.save_act.triggered.connect(lambda: self.save_filter_dialog())
        self.save_act.setVisible(False)
        self.search.setMinimumWidth(70)           # the same with the bookmark and without
        self.search.installEventFilter(self)
        bar.addWidget(self.search, 1)
        self._date_group = QButtonGroup(self)
        self._date_chips = []
        for days, key in ((None, 'lib_any_date'), (1, 'lib_today'),
                          (7, 'lib_chip_7d'), (30, 'lib_chip_30d')):
            b = self._chip()
            b.setProperty('days', days)
            b.setProperty('trkey', key)
            self._date_group.addButton(b)
            self._date_chips.append(b)
            bar.addWidget(b)
        self._date_chips[0].setChecked(True)
        self._date_group.buttonClicked.connect(self._on_date_chip)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet("color:#2a2a2a;")
        bar.addWidget(sep)
        self._mod_bar = QHBoxLayout()
        self._mod_bar.setSpacing(6)
        self._mod_chips = {}
        bar.addLayout(self._mod_bar)
        main.addLayout(bar)

        # study table
        self.model = _StudyModel(self._tr, self)
        self.proxy = _StudyProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setHorizontalHeader(_Header(self.table))
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setIconSize(QSize(42, 18))
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setStretchLastSection(False)
        hh.setMinimumSectionSize(40)
        # What the columns were given here.  One that is not as wide any more
        # has its width from the user, and keeps it: also when that happens to
        # be, while it is dragged, what it was given before.
        self._given = {**_WIDTHS, **{c: usual for c, (_least, usual) in _GIVING_WAY.items()}}
        self._by_user = set()
        self._least = {c: least for c, (least, _usual) in _GIVING_WAY.items()}
        for col, width in self._given.items():
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(col, width)
        for n, col in enumerate(_COL_FIELDS):         # next to the patient
            hh.moveSection(hh.visualIndex(col), C_PATIENT + 1 + n)
            hh.setSectionHidden(col, True)
        hh.setSectionResizeMode(C_DESC, QHeaderView.ResizeMode.Stretch)
        self._fit_timer = QTimer(self, singleShot=True, interval=0)
        self._fit_timer.timeout.connect(self._fit_table)
        hh.sectionResized.connect(lambda *_: self._fit_timer.start())     # by the user
        hh.dragged.connect(self._fit_table)
        self.table.viewport().installEventFilter(self)
        self.table.sortByColumn(C_DATE, Qt.SortOrder.DescendingOrder)
        self.table.setDragEnabled(True)            # onto a collection
        self.table.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._study_menu)
        self.table.doubleClicked.connect(lambda _i: self.open_current())
        self.table.installEventFilter(self)
        self._ime_tail = ''          # text being composed on the list, shown at the end of the search box
        self.table.selectionModel().selectionChanged.connect(
            lambda *_: self._select_timer.start())

        self.empty_title = QLabel()
        self.empty_title.setObjectName('title')
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_body = QLabel()
        self.empty_body.setObjectName('dim')
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_body.setWordWrap(True)
        self.empty_btn = QPushButton()
        self.empty_btn.setObjectName('primary')
        self.empty_btn.clicked.connect(self.add_folder_dialog)
        welcome = QVBoxLayout()
        welcome.addStretch(1)
        welcome.addWidget(self.empty_title)
        welcome.addSpacing(6)
        welcome.addWidget(self.empty_body)
        welcome.addSpacing(14)
        welcome.addWidget(self.empty_btn, 0, Qt.AlignmentFlag.AlignCenter)
        welcome.addStretch(1)
        welcome_w = QFrame()
        welcome_w.setObjectName('pane')
        welcome_w.setLayout(welcome)
        self.note = QLabel()
        self.note.setObjectName('bigdim')
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.setWordWrap(True)
        note_l = QVBoxLayout()
        note_l.addWidget(self.note)
        note_w = QFrame()
        note_w.setObjectName('pane')
        note_w.setLayout(note_l)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)       # 0
        self.stack.addWidget(welcome_w)        # 1: no folders yet
        self.stack.addWidget(note_w)           # 2: nothing to list

        # selected study: series and details
        self.series = QListWidget()
        self.series.setViewMode(QListView.ViewMode.IconMode)
        self.series.setFlow(QListView.Flow.LeftToRight)
        self.series.setWrapping(True)
        self.series.setResizeMode(QListView.ResizeMode.Adjust)
        self.series.setMovement(QListView.Movement.Static)
        self.series.setIconSize(QSize(112, 112))
        self.series.setGridSize(QSize(132, 144))
        self.series.setUniformItemSizes(True)
        self.series.setWordWrap(False)
        self.series.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.series.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.series.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.series.itemDoubleClicked.connect(
            lambda it: self.open_current(it.data(Qt.ItemDataRole.UserRole) or ''))
        self.series.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.series.customContextMenuRequested.connect(self._series_menu)
        self._blank = QPixmap(THUMB_PX, THUMB_PX)
        self._blank.fill(QColor('#1c1c1c'))

        self.d_title = _ElideLabel()
        self.d_title.setObjectName('title')
        self.d_sub = _ElideLabel()
        self.d_sub.setObjectName('dim')
        self._status_group = QButtonGroup(self)
        self._status_btns = {}
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        for st in (STATUS_UNREAD, STATUS_ACTIVE, STATUS_DONE):
            b = self._chip()
            self._status_group.addButton(b, st)
            self._status_btns[st] = b
            status_row.addWidget(b)
        self._status_group.idClicked.connect(self._on_status_clicked)
        self.star_btn = QPushButton()
        self.star_btn.setObjectName('star')
        self.star_btn.setCheckable(True)
        self.star_btn.clicked.connect(self._on_star_clicked)
        status_row.addStretch(1)
        status_row.addWidget(self.star_btn)
        self.l_tags = QLabel()
        self.l_tags.setObjectName('section')
        self.tags = QLineEdit()
        self.tags.editingFinished.connect(self._save_tags)
        self.l_memo = QLabel()
        self.l_memo.setObjectName('section')
        self.memo = QPlainTextEdit()
        self.memo.setTabChangesFocus(True)
        self.memo.setMinimumHeight(64)
        self.memo.textChanged.connect(self._on_memo_changed)
        self._memo_timer = QTimer(self)
        self._memo_timer.setSingleShot(True)
        self._memo_timer.setInterval(700)
        self._memo_timer.timeout.connect(self._save_memo)
        self.l_loc = QLabel()
        self.l_loc.setObjectName('section')
        self.d_loc = _ElideLabel(Qt.TextElideMode.ElideMiddle)
        self.d_loc.setObjectName('dim')
        self.open_btn = QPushButton()
        self.open_btn.setObjectName('primary')
        self.open_btn.clicked.connect(lambda: self.open_selected())
        self.reveal_btn = QPushButton()
        self.reveal_btn.clicked.connect(self._reveal_current)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addWidget(self.open_btn)
        btn_row.addWidget(self.reveal_btn)
        btn_row.addStretch(1)

        top = Qt.AlignmentFlag.AlignTop
        detail = QGridLayout()
        detail.setContentsMargins(12, 10, 12, 12)
        detail.setHorizontalSpacing(10)
        detail.setVerticalSpacing(8)
        detail.addWidget(self.d_title, 0, 0, 1, 2)
        detail.addWidget(self.d_sub, 1, 0, 1, 2)
        detail.addLayout(status_row, 2, 0, 1, 2)
        detail.addWidget(self.l_tags, 3, 0)
        detail.addWidget(self.tags, 3, 1)
        detail.addWidget(self.l_memo, 4, 0, top)
        detail.addWidget(self.memo, 4, 1)
        detail.addWidget(self.l_loc, 5, 0, top)
        detail.addWidget(self.d_loc, 5, 1)
        detail.addLayout(btn_row, 6, 0, 1, 2)
        detail.setColumnStretch(1, 1)
        detail.setRowStretch(4, 1)
        self.detail = QFrame()
        self.detail.setObjectName('pane')
        self.detail.setLayout(detail)
        self.detail.setFixedWidth(_DETAIL_WIDTH)

        self.fields = _FieldsForm(self._tr, self._chip)
        self.fields.edited.connect(self._on_fields_edited)
        self.fields.hide_btn.clicked.connect(self.hide_diagnoses)
        self.fields.show_btn.clicked.connect(self._show_answer)
        self._fields_timer = QTimer(self)
        self._fields_timer.setSingleShot(True)
        self._fields_timer.setInterval(700)
        self._fields_timer.timeout.connect(self._save_fields)
        self.right = QWidget()                   # the details move here above the fields
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)
        right.addWidget(self.fields, 1)
        self.right.hide()

        lower = self._lower = QHBoxLayout()
        lower.setContentsMargins(0, 0, 0, 0)
        lower.setSpacing(10)
        lower.addWidget(self.series, 1)
        lower.addWidget(self.detail)
        lower_w = QWidget()
        lower_w.setLayout(lower)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.stack)
        split.addWidget(lower_w)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([620, 320])
        body = QHBoxLayout()
        body.setSpacing(10)
        body.addWidget(split, 1)
        body.addWidget(self.right)
        main.addLayout(body, 1)
        main_w = QWidget()
        main_w.setLayout(main)
        main.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(main_w, 1)

        self._select_timer = QTimer(self)      # collapses bursts of arrow-key moves
        self._select_timer.setSingleShot(True)
        self._select_timer.setInterval(70)
        self._select_timer.timeout.connect(self._show_current)

        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find.activated.connect(self._focus_search)

    def _chip(self):
        b = QPushButton()
        b.setCheckable(True)
        b.setProperty('chip', True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b

    def retranslate(self):
        tr = self._tr
        self.add_btn.setText(tr('lib_add_folder'))
        self.new_btn.setText(tr('lib_cl_new'))
        self.more_btn.setToolTip(tr('lib_more_tip'))
        self.stop_btn.setText(tr('lib_stop'))
        self.search.setPlaceholderText(tr('lib_search_ph'))
        self.save_act.setText(tr('lib_sf_save'))
        self.save_act.setToolTip(tr('lib_sf_tip'))
        for b in self._date_chips:
            b.setText(tr(b.property('trkey')))
        for st, b in self._status_btns.items():
            b.setText(tr(_STATUS_KEYS[st]))
        self.star_btn.setText(tr('lib_star'))
        self.l_tags.setText(tr('lib_tags'))
        self.tags.setPlaceholderText(tr('lib_tags_ph'))
        self.l_memo.setText(tr('lib_memo'))
        self.memo.setPlaceholderText(tr('lib_memo_ph'))
        self.l_loc.setText(tr('lib_location'))
        self.open_btn.setText(tr('lib_open'))
        self.reveal_btn.setText(tr('lib_reveal'))
        self.empty_title.setText(tr('lib_empty_title'))
        self.empty_body.setText(tr('lib_empty_body'))
        self.empty_btn.setText(tr('lib_add_folder'))
        self.fields.retranslate()
        self._arranged = None              # other words, other widths
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(_COL_KEYS) - 1)
        self.detail.layout().activate()    # or _fit_columns goes by the widths of the old words
        self.reload()

    # ── data ──────────────────────────────────────────────────
    def _prepare(self, r):
        tr = self._tr
        names, tips, online = [], [], False
        for rid, _n in r['locations']:
            root = self._roots.get(rid)
            if root is None:
                continue
            sub = r['subdirs'].get(rid, '')
            name = root['name']
            if sub and root['kind'] == 'folder':
                name = f"{name} › {sub.replace('/', ' › ')}"
            path = os.path.join(root['path'], *sub.split('/')) if sub else root['path']
            if root['online']:
                online = True
                names.append(name)
                tips.append(path)
            else:
                names.append(f"{name} ({tr('lib_offline')})")
                tips.append(f"{path}  ({tr('lib_offline')})")
        r['online'] = online
        # A de-identified copy is a study of its own to the index; it is not
        # one more study to read.
        r['anonymous'] = all(self._is_anonymous(rid) for rid, _n in r['locations'])
        r['loc_text'] = ', '.join(names)
        r['loc_tip'] = '\n'.join(tips)
        r['sexage'] = ' / '.join(x for x in (r['sex'], r['age']) if x)
        r['date_fmt'] = _fmt_day(r['study_date'])
        r['day'] = _to_day(r['study_date'])
        r['mod_text'] = '/'.join(r['modalities'])
        r['mod_set'] = set(r['modalities'])
        r['counts'] = f"{r['n_series']} / {r['n_images']:,}"
        self._derive_text(r)
        return r

    def _derive_text(self, r):
        """What depends on what the user typed."""
        first = r['comment'].strip().split('\n', 1)[0]
        r['comment_line'] = '  ·  '.join(x for x in (first, r['tags']) if x)
        r['blob'] = ' '.join((
            r['patient_name'], r['patient_id'], r['description'], r['accession'],
            r['comment'], r['tags'], r['mod_text'], r['date_fmt'], r['study_date'],
            r['institution'], r['loc_text'],
            *(_field_text(self._tr, fields, f) for fields in r['fields'].values()
              for f in fields))).casefold()

    def reload(self):
        """Re-read folders and studies, keeping the selection."""
        keep = self._selected_uids()
        current = self._current_uid()
        self._roots = {r['id']: r for r in self._library.roots()}
        rows = [self._prepare(r) for r in self._library.studies()]
        if self._view[0] in ('root', 'dir') and self._view[1] not in self._roots:
            self._view = ('quick', 'all')
        elif self._view[0] == 'dir' and not any(
                _StudyProxy.in_view(r, self._view, None) for r in rows):
            self._view = ('root', self._view[1])     # the subfolder is gone
        self._expanded = {v for v in self._expanded if v[1] in self._roots}
        self._filters = self._library.filters()
        if not any(f['name'] == self._applied and f['view'] == self._view for f in self._filters):
            self._applied = None
        self.proxy.view = self._view
        hiding = frozenset(
            r['id'] for r in self._roots.values() if r['purpose'] == 'teaching'
            and self._is_collection(r['id'])) if self._library.setting('hide_diagnoses') else frozenset()
        if hiding != self._hiding:
            self._hiding, self._answer_shown = hiding, False
            self.hiding_changed.emit()
        self._arrange()
        self.model.set_rows(rows)
        self._rebuild_mod_chips()
        self._rebuild_sources()
        self._offer_save()
        self._restore_selection(keep, current)
        self._update_stack()
        self._select_timer.start()

    def _rebuild_sources(self):
        tr = self._tr
        today = date.today()
        rows = self.model.rows
        bar = self.tree.verticalScrollBar()
        scroll = bar.value()
        self.tree.blockSignals(True)
        self.tree.clear()
        dim = QBrush(QColor('#8a8a8a'))

        def section(text):
            it = QTreeWidgetItem(self.tree, [text, ''])
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            f = it.font(0)
            f.setBold(True)
            f.setPixelSize(13)
            it.setFont(0, f)
            it.setForeground(0, dim)
            return it

        quick = section(tr('lib_quick'))
        for key, label in _QUICK:
            n = sum(1 for r in rows if _StudyProxy.in_view(r, ('quick', key), today))
            self._source_entry(quick, tr(label), n, ('quick', key))
        saved = [f for f in self._filters if f['view'] is not None]    # its folder is there
        if saved:
            filters = section(tr('lib_sf_head'))
            for f in saved:
                self._source_entry(filters, f['name'], self._count(f, today),
                                   ('saved', f['name'])).setToolTip(0, ' · '.join(
                                       self._words_for(**{**f, 'name': None})))
            filters.setExpanded(True)
        folders = section(tr('lib_folders'))
        collections = section(tr('lib_collections'))
        self.tree.collections = {r['id'] for r in self._roots.values() if self._is_collection(r['id'])}
        for root in self._roots.values():
            view = ('root', root['id'])
            copies = root['id'] in self.tree.collections
            name = self._marked_name(root)
            it = self._source_entry(collections if copies else folders,
                                    name, root['n_studies'], view)
            it.setToolTip(0, root['path'] if not copies else "{}\n{}: {}".format(
                root['path'], tr('lib_cl_purpose'), self._purpose_name(root)))
            if not root['online']:
                it.setText(0, f"{name}  ({tr('lib_offline')})")
                f = it.font(0)
                f.setItalic(True)
                it.setFont(0, f)
                it.setForeground(0, QBrush(QColor('#6a6a6a')))
            if not copies:            # the folders in a collection are ours, one per study
                self._attach_dirs(it, view, _dir_tree(rows, root['id']))
        quick.setExpanded(True)
        folders.setExpanded(True)
        collections.setExpanded(True)
        self.tree.blockSignals(False)
        # The list is rebuilt on every change (a scan in progress, a status
        # click): leave a long folder tree where the user had scrolled it.
        self.tree.doItemsLayout()
        bar.setValue(scroll)

    def _marked_name(self, root):
        """A folder's name in lists: a collection of de-identified copies is
        told apart from one that takes the studies as they are."""
        if hvc.set_of(root['ctype']):
            return self._tr('lib_an_mark').format(name=root['name'])
        return root['name']

    def _purpose_name(self, root):
        purpose = root['purpose']
        return self._tr(f'lib_pp_{purpose}') if purpose in hvc.PURPOSES else purpose

    def _source_entry(self, parent, text, count, view):
        it = QTreeWidgetItem(parent, [text, f"{count:,}"])
        it.setData(0, Qt.ItemDataRole.UserRole, view)
        it.setForeground(1, QBrush(QColor('#8a8a8a')))
        it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if view == (self._view if self._applied is None else ('saved', self._applied)):
            self.tree.setCurrentItem(it)
        return it

    def _attach_dirs(self, item, view, node):
        """Give a folder entry its subfolders.  They are created only once the
        entry is open: a folder with thousands of study folders below it costs
        nothing until someone looks inside."""
        if not node.kids:
            return
        item.setData(0, Qt.ItemDataRole.UserRole + 1, node)
        cur = self._view
        below = (cur[0] == 'dir' and cur[1] == view[1]
                 and (view[0] == 'root' or cur[2].startswith(view[2] + '/')))
        if view in self._expanded or below:
            self._fill_dirs(item)
            item.setExpanded(True)
        else:
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

    def _fill_dirs(self, item):
        view = item.data(0, Qt.ItemDataRole.UserRole)
        node = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if node is None or item.childCount():
            return
        rid = view[1]
        root = self._roots.get(rid)
        for label, path, kid in _dir_children(node, view[2] if view[0] == 'dir' else ''):
            child_view = ('dir', rid, path)
            it = self._source_entry(item, label, kid.n, child_view)
            if root is not None:
                it.setToolTip(0, os.path.join(root['path'], *path.split('/')))
                if not root['online']:
                    it.setForeground(0, QBrush(QColor('#6a6a6a')))
            self._attach_dirs(it, child_view, kid)

    def _on_source_expanded(self, item):
        view = item.data(0, Qt.ItemDataRole.UserRole)
        if view and view[0] in ('root', 'dir'):
            self._expanded.add(view)
            self.tree.blockSignals(True)
            self._fill_dirs(item)
            self.tree.blockSignals(False)

    def _on_source_collapsed(self, item):
        view = item.data(0, Qt.ItemDataRole.UserRole)
        if view:
            self._expanded.discard(view)
        else:
            item.setExpanded(True)             # section headers stay open

    def _rebuild_mod_chips(self):
        """A button for each of the most frequent modalities, and for those
        the list is limited to."""
        counts = {}
        for r in self.model.rows:
            for m in r['modalities']:
                counts[m] = counts.get(m, 0) + 1
        wanted = [m for m, _n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))][:7]
        active = self.proxy.mods
        for m in sorted(active - set(wanted)):
            if len(wanted) >= 7:                  # the bar is not to grow
                wanted.remove(next(x for x in reversed(wanted) if x not in active))
            wanted.append(m)
        if wanted != list(self._mod_chips):
            for b in self._mod_chips.values():
                self._mod_bar.removeWidget(b)
                b.deleteLater()
            self._mod_chips = {}
            for m in wanted:
                b = self._mod_chips[m] = self._chip()
                b.setText(m)
                b.clicked.connect(self._on_mod_chip)
                self._mod_bar.addWidget(b)
        for m, b in self._mod_chips.items():
            b.setChecked(m in active)

    def _composing_on_list(self):
        return bool(self._ime_tail) and self.window().focusWidget() is self.table

    def _is_collection(self, rid):
        root = self._roots.get(rid)
        return root is not None and root['kind'] != 'folder'

    def _is_anonymous(self, rid):
        """A collection that only takes de-identified copies."""
        return self._is_collection(rid) and bool(hvc.set_of(self._roots[rid]['ctype']))

    def _viewed_root(self):
        """Id of the folder or collection the list is showing, or None."""
        return self._view[1] if self._view[0] in ('root', 'dir') else None

    def _viewed_collection(self):
        """Id of the collection the list is showing, or None."""
        view = self._view
        return view[1] if view[0] == 'root' and self._is_collection(view[1]) else None

    def _arrange(self):
        """Set the page up for what the list shows.  For a research or teaching
        collection that is: its fields on the right under the study's details,
        with the height that writing takes, and the main ones in the list."""
        rid = self._viewed_collection()
        purpose = self._roots[rid]['purpose'] if rid is not None else ''
        if purpose not in hvc.FIELDS:
            rid, purpose = None, ''
        self.model.collection = rid
        anonymous = rid is not None and self._is_anonymous(rid)
        hiding = rid in self._hiding
        self.proxy.text_of = self._visible_text if hiding else _all_text
        if (purpose, anonymous, hiding) == self._arranged:
            return
        self._arranged = (purpose, anonymous, hiding)
        hh = self.table.horizontalHeader()
        for col, field in _COL_FIELDS.items():
            hh.setSectionHidden(col, field not in _FIELD_COLS.get(purpose, ())
                                or (field == 'subject' and anonymous)
                                or (hiding and field in _ANSWERS))
        for col in (C_DESC, C_MEMO):
            hh.setSectionHidden(col, hiding)
        hh.setSectionHidden(C_LOC, bool(purpose))            # all in the same place
        hh.setSectionHidden(C_ID, bool(purpose) and anonymous)     # the same as the name
        # With more columns than fit, one that takes what is left gets nothing.
        hh.setSectionResizeMode(C_DESC, QHeaderView.ResizeMode.Interactive if purpose
                                else QHeaderView.ResizeMode.Stretch)
        if purpose:
            self.table.setColumnWidth(C_DESC, _DESC_WIDTH)
        self._fit_titles()
        self._fit_table()
        if hh.isSectionHidden(hh.sortIndicatorSection()):
            self.table.sortByColumn(C_DATE, Qt.SortOrder.DescendingOrder)
        for w in (self.l_loc, self.d_loc):
            w.setVisible(not purpose)
        self.memo.setMinimumHeight(72 if purpose else 64)
        self.memo.setMaximumHeight(72 if purpose else 16777215)      # no limit
        self.detail.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed if purpose
                                  else QSizePolicy.Policy.Preferred)
        if purpose:
            self.fields.set_up(purpose, anonymous, hiding)
            self.right.layout().insertWidget(0, self.detail)
        else:
            self.right.hide()
            self._lower.addWidget(self.detail)
        self._cover()
        self._fit_columns()
        self.right.setVisible(bool(purpose))

    # hiding the diagnoses of teaching cases
    def hides_diagnosis(self, key):
        """Whether the viewer should not show what a study is described as.
        key: the second argument of open_files, or a path."""
        return bool(key) and key.startswith('study:') and any(
            key.endswith(f'@{rid}') for rid in self._hiding)

    def hide_diagnoses(self, on):
        """In every teaching collection, until it is switched off again."""
        self._flush_edits()
        self._library.set_setting('hide_diagnoses', '1' if on else '')
        self.reload()

    def _show_answer(self):
        """Show what is hidden, for the selected study and as long as it is."""
        self._answer_shown = not self._answer_shown
        self._show_current()

    def _covers(self):
        return bool(self._arranged and self._arranged[2]) and not self._answer_shown

    def _cover(self):
        covered, focus = self._covers(), self.window().focusWidget()
        for w in (self.l_tags, self.tags, self.l_memo, self.memo):
            w.setVisible(not covered)
        if self._arranged[0]:
            self.fields.cover(covered)
        if focus is not None and self.isAncestorOf(focus) and focus.isHidden():
            # Qt gives the focus to the next field, where the arrow key that is
            # meant for the list would choose another category.
            self.table.setFocus()
        i = self.model.row_of(self._detail_uid)
        if i >= 0:                       # now, not when the details are shown again
            self.d_sub.setText(self._about(self.model.rows[i]))

    def _about(self, row):
        """The line below the name in the details."""
        return '  ·  '.join(x for x in (
            row['patient_id'], row['sexage'], row['date_fmt'], row['mod_text'],
            '' if self._covers() else row['description']) if x)

    def _visible_text(self, r, rid=None):
        """What a search goes through while diagnoses are hidden: what is seen
        in the collection the list shows, or in another."""
        fields = {f: text for f, text in r['fields'].get(rid or self.model.collection, {}).items()
                  if f in hvc.FIELDS['teaching'] and f not in _ANSWERS}
        return ' '.join((
            r['patient_name'], r['patient_id'], r['mod_text'], r['date_fmt'], r['study_date'],
            *(_field_text(self._tr, fields, f) for f in fields))).casefold()

    def _least_widths(self):
        """(of the sources, of the details below the list, of the right column,
        of the page), whatever the list shows: a window made narrow must not
        grow when something else is chosen."""
        side = max(170, self._side.layout().minimumSize().width())
        detail = max(_DETAIL_WIDTH, self.detail.minimumSizeHint().width())
        right = max(self.fields.needed_width(), self.detail.minimumSizeHint().width())
        table = max(self.stack.minimumSizeHint().width(), self.series.minimumSizeHint().width())
        rest = max(self._bar.minimumSize().width(), table + 10 + right,
                   self.series.minimumSizeHint().width() + 10 + detail)
        edge = self.layout().contentsMargins()
        return side, detail, right, edge.left() + side + self.layout().spacing() + rest + edge.right()

    def _fit_columns(self):
        """The sources and the right column are narrower in a narrow window."""
        side, detail, right, least = self._least_widths()
        spare = max(0, self.width() - least)
        wide = min(270, side + spare // 2)
        right = min(max(400, right), right + (spare - (wide - side)) // 2)
        typed = bool(self._arranged and self._arranged[0])
        for w, width in ((self._side, max(side, wide)), (self.right, right),
                         (self.detail, right if typed else detail)):
            if w.minimumWidth() != width or w.maximumWidth() != width:
                w.setFixedWidth(width)

    def _is_ours(self, column):
        """True for a column that is shown and has not been given a width by the user."""
        hh = self.table.horizontalHeader()
        if hh.isSectionHidden(column):
            return False
        if hh.sectionSize(column) != self._given[column]:
            self._by_user.add(column)
        return column not in self._by_user

    def _fit_titles(self):
        """Room for the titles of the columns, in the language they are in now,
        and for the date, which says nothing when its end is missing."""
        hh = self.table.horizontalHeader()
        self.table.ensurePolished()
        text = QFontMetricsF(self.table.font())             # (digits are not equally wide in every font)
        day = math.ceil(max(text.horizontalAdvance(f'{n * 4}-{n * 2}-{n * 2}') for n in '0123456789')) + 2 * 11
        for c, width in _WIDTHS.items():
            if self._is_ours(c):
                self._given[c] = max(width, hh.title_width(c), day if c == C_DATE else 0)
                hh.resizeSection(c, self._given[c])
        for c, (least, usual) in _GIVING_WAY.items():
            self._least[c] = min(usual, max(least, hh.title_width(c)))

    def _fit_table(self):
        """The memo and the location make room for the description, which gets
        what the other columns leave.  Not those the user has given a width."""
        hh = self.table.horizontalHeader()
        plain = not (self._arranged and self._arranged[0])       # all columns, no fields
        ours = [c for c in _GIVING_WAY if self._is_ours(c)]
        room = self.table.viewport().width() - sum(
            hh.sectionSize(c) for c in range(hh.count()) if c != C_DESC and c not in ours)
        spare = [_GIVING_WAY[c][1] - self._least[c] for c in ours]       # above the least
        given = sum(spare)
        if plain:
            given = min(given, max(0, room - _DESC_WIDTH - sum(self._least[c] for c in ours)))
        for n, c in enumerate(ours):         # exactly that much, or the description is a pixel off
            more = round(given * spare[n] / (sum(spare[n:]) or 1))
            given -= more
            self._given[c] = self._least[c] + more
            hh.resizeSection(c, self._given[c])
            room -= self._given[c]
        if plain:
            stretch = QHeaderView.ResizeMode.Stretch
            if room >= _DESC_WIDTH:
                hh.setSectionResizeMode(C_DESC, stretch)
            elif hh.sectionResizeMode(C_DESC) == stretch:
                hh.setSectionResizeMode(C_DESC, QHeaderView.ResizeMode.Interactive)
                hh.resizeSection(C_DESC, _DESC_WIDTH)

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(self._least_widths()[-1])
        return size

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_columns()
        self.layout().activate()                 # or the old widths are seen for a moment

    def _update_stack(self):
        shown = self._viewed_collection()
        if not self._roots or (shown is None and not self.model.rows
                               and all(self._is_collection(r) for r in self._roots)):
            self.stack.setCurrentIndex(1)
        elif self.proxy.rowCount() == 0:
            if self._composing_on_list():
                # "ㄱ" matches nothing, "김" will.  Swapping the list for the
                # "no studies match" page here would hide the widget that has
                # the focus: the syllable breaks up and the keyboard goes dead.
                # The list stays, empty, until the composition ends
                # (_compose_search calls this again).
                return
            empty = shown is not None and not self._roots[shown]['n_studies']
            busy = self.scanner.busy() and (empty or not self.model.rows)
            self.note.setText(self._tr('lib_indexing' if busy else
                                       'lib_cl_empty' if empty else 'lib_no_match'))
            self.stack.setCurrentIndex(2)
        else:
            self.stack.setCurrentIndex(0)

    # ── selection ─────────────────────────────────────────────
    def _row_at(self, proxy_index):
        if not proxy_index.isValid():
            return None
        return self.model.rows[self.proxy.mapToSource(proxy_index).row()]

    def _selected_rows(self):
        sm = self.table.selectionModel()
        return [self._row_at(i) for i in sm.selectedRows()]

    def _selected_uids(self):
        return [r['study_uid'] for r in self._selected_rows()]

    def _current_row(self):
        sm = self.table.selectionModel()
        idx = self.table.currentIndex()
        if idx.isValid() and sm.isRowSelected(idx.row(), QModelIndex()):
            return self._row_at(idx)
        rows = self._selected_rows()
        return rows[0] if rows else None

    def _current_uid(self):
        r = self._current_row()
        return r['study_uid'] if r else None

    def _restore_selection(self, uids, current):
        sm = self.table.selectionModel()
        sm.blockSignals(True)
        sm.clearSelection()
        flags = (QItemSelectionModel.SelectionFlag.Select
                 | QItemSelectionModel.SelectionFlag.Rows)
        cur_idx = None
        for uid in uids:
            i = self.model.row_of(uid)
            if i < 0:
                continue
            idx = self.proxy.mapFromSource(self.model.index(i, 0))
            if idx.isValid():
                sm.select(idx, flags)
                if uid == current:
                    cur_idx = idx
        if cur_idx is not None:
            sm.setCurrentIndex(cur_idx, QItemSelectionModel.SelectionFlag.NoUpdate)
        sm.blockSignals(False)
        self.table.viewport().update()

    def _select_first_if_none(self):
        if self.proxy.rowCount() and not self.table.selectionModel().hasSelection():
            self.table.selectRow(0)

    # ── filters ───────────────────────────────────────────────
    def _refilter(self):
        self.proxy.invalidate()
        self._update_stack()
        self._select_timer.start()

    def _on_source_changed(self, item, _prev):
        # Called by the tree while its current entry changes: it must not be
        # filled anew in here.
        view = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if not view:
            return
        if view[0] == 'saved':
            f = next(f for f in self._filters if f['name'] == view[1])
            self._applied = self._last_filter = f['name']
            self._set_conditions(f['text'], f['days'], f['mods'])
            self._show_view(f['view'])
            return
        leaving = self._applied is not None
        if view == self._view and not leaving:
            return
        self._applied, self._last_filter = None, ''
        if leaving:                               # what came with the filter goes with it
            self._set_conditions()
        self._show_view(view)

    def _show_view(self, view):
        self._view = view
        self.proxy.view = view
        self._answer_shown = False
        self._offer_save()
        self._arrange()
        self._cover()
        self._refilter()

    def _set_conditions(self, text='', days=None, mods=()):
        """Fill in the search box and the buttons next to it."""
        self._setting = True
        self._ime_tail = ''
        self.search.setText(text)
        self._setting = False
        self.proxy.tokens = text.casefold().split()
        self.proxy.days, self.proxy.mods = days, set(mods)
        for b in self._date_chips:
            if b.property('days') == days:
                b.setChecked(True)
        self._rebuild_mod_chips()

    def _on_search(self, text):
        self.proxy.tokens = text.casefold().split()
        self._on_conditions()

    def _on_date_chip(self, button):
        self.proxy.days = button.property('days')
        self._on_conditions()

    def _on_mod_chip(self):
        self.proxy.mods = {m for m, b in self._mod_chips.items() if b.isChecked()}
        self._on_conditions()

    def _on_conditions(self):
        """The user changed what the list is limited to."""
        if self._setting:
            return
        if self._applied is not None:             # that is not the saved one any more
            self._applied = None
            self._rebuild_sources()
        self._offer_save()
        self._refilter()

    # ── saved filters ─────────────────────────────────────────
    def _count(self, f, today):
        """How many studies a saved filter finds."""
        view, tokens = f['view'], f['text'].casefold().split()
        rid = view[1] if view[0] == 'root' and view[1] in self._hiding else None
        text_of = _all_text if rid is None else partial(self._visible_text, rid=rid)
        return sum(_StudyProxy.matches(r, today, view, f['days'], f['mods'], tokens, text_of)
                   for r in self.model.rows)

    def _words_for(self, view, text, days, mods, name=None):
        """What a filter does, for its tooltip or as a name for it."""
        if view[0] == 'quick':
            where = self._tr(dict(_QUICK).get(view[1], 'lib_all'))
        else:
            where = ' › '.join((self._root_name(view[1]),
                                *(view[2].split('/') if view[0] == 'dir' else ())))
        chip = next((b.text() for b in self._date_chips if b.property('days') == days), '')
        return [x for x in (where, ' '.join(text.split()), '/'.join(sorted(mods)),
                            chip if days is not None else '') if x]

    def _offer_save(self):
        """The bookmark in the search box is there when there is something to
        save: the list is limited to something, and no saved filter does that."""
        now = (self.proxy.tokens, self.proxy.days, self.proxy.mods)
        self.save_act.setVisible(any(x not in (None, [], set()) for x in now) and not any(
            f['view'] == self._view and (f['text'].casefold().split(), f['days'], f['mods']) == now
            for f in self._filters))

    def save_filter_dialog(self):
        """Ask for a name for what the list is limited to now."""
        tr = self._tr
        words = self._words_for(self._view, self.search.text(), self.proxy.days, self.proxy.mods)
        name = self._last_filter or ' · '.join(
            words[1:] if self._view == ('quick', 'all') else words)[:60]
        while True:
            name, ok = QInputDialog.getText(self, tr('lib_sf_save'), tr('lib_sf_name'), text=name)
            name = ' '.join(name.split())[:80]
            if not ok or not name:
                return
            if not any(f['name'] == name for f in self._filters) or QMessageBox.question(
                    self, tr('lib_sf_save'), tr('lib_sf_there').format(name=name)
            ) == QMessageBox.StandardButton.Yes:
                break
        self.save_filter(name)

    def save_filter(self, name):
        """Keep what the list is limited to now, under a name."""
        self._library.save_filter(name, self._view, self.search.text().strip(), self.proxy.days,
                                  self.proxy.mods)
        self._applied = self._last_filter = name
        self._filters = self._library.filters()
        self._rebuild_sources()
        self._offer_save()
        self.message.emit(self._tr('lib_sf_msg').format(name=name))

    def rename_filter(self, name, new):
        """-> whether it was; another filter may have that name."""
        if new != name and not self._library.rename_filter(name, new):
            return False
        if self._applied == name:
            self._applied = self._last_filter = new
        self.reload()
        return True

    def delete_filter(self, name):
        self._library.delete_filter(name)
        self.reload()

    def _filter_menu(self, name, pos):
        tr = self._tr
        menu = QMenu(self)
        a_rename = menu.addAction(tr('lib_rename'))
        a_delete = menu.addAction(tr('lib_sf_delete'))
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is a_delete:
            self.delete_filter(name)
        elif chosen is a_rename:
            new, label = name, tr('lib_sf_name')
            while True:
                new, ok = QInputDialog.getText(self, tr('lib_sf_head'), label, text=new)
                new = ' '.join(new.split())[:80]
                if not ok or not new or self.rename_filter(name, new):
                    return
                label = tr('lib_sf_taken')

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def focus_list(self):
        self.table.setFocus()
        self._select_first_if_none()

    # ── detail pane ───────────────────────────────────────────
    def _show_current(self):
        rows = self._selected_rows()
        row = self._current_row()
        # The list is rebuilt while a scan runs; if the same study is still
        # selected, a field the user is typing in must be left alone.
        same = row is not None and row['study_uid'] == self._detail_uid
        if not same:
            self._flush_edits()
            self._answer_shown = False
        self._cover()
        self.fields.show_btn.setEnabled(len(rows) == 1)
        self._show_fields(rows)
        self._filling = True
        try:
            enabled = row is not None
            for w in (self.tags, self.memo, self.star_btn, self.reveal_btn,
                      *self._status_btns.values()):
                w.setEnabled(enabled)
            if row is None:
                self._detail_uid = None
                self.d_title.setText('')
                self.d_sub.setText(self._tr('lib_no_selection') if self._roots else '')
                self.d_loc.setText('')
                self.tags.clear()
                self.memo.clear()
                self.star_btn.setChecked(False)
                self._check_status(None)
                self.open_btn.setEnabled(False)
                self._set_series(None)
                return
            self._detail_uid = row['study_uid']
            if len(rows) > 1:
                self.d_title.setText(self._tr('lib_n_selected').format(n=len(rows)))
            else:
                self.d_title.setText(row['patient_name'] or '—')
            self.d_sub.setText(self._about(row))
            self.d_loc.setText(row['loc_tip'])
            if not (same and self.tags.hasFocus()):
                self.tags.setText(row['tags'])
            typing = same and (self.memo.hasFocus() or self._memo_timer.isActive())
            if not typing and self.memo.toPlainText() != row['comment']:
                self.memo.setPlainText(row['comment'])
            self.star_btn.setChecked(row['flagged'])
            self._check_status(row['status'])
            self.open_btn.setEnabled(row['online'])
            self.reveal_btn.setEnabled(row['online'])
            self._set_series(row)
        finally:
            self._filling = False

    def _check_status(self, status):
        self._status_group.setExclusive(False)
        for st, b in self._status_btns.items():
            b.setChecked(st == status)
        self._status_group.setExclusive(True)

    def _apply(self, uids, **changes):
        """Update rows after an edit without rebuilding the table."""
        for uid in uids:
            i = self.model.row_of(uid)
            if i < 0:
                continue
            self.model.rows[i].update(changes)
            self._derive_text(self.model.rows[i])
            self.model.touch(i)
            self._sync_later(rid for rid, _n in self.model.rows[i]['locations'])
        self._rebuild_sources()

    def _sync_later(self, root_ids):
        ids = {rid for rid in root_ids if self._is_collection(rid)}
        if ids:
            self._unsaved |= ids
            self._sync_timer.start()

    def _sync_collections(self):
        self._sync_timer.stop()
        ids, self._unsaved = self._unsaved, set()
        library = self._library

        def work():
            try:
                for rid in ids:
                    library.sync_collection(rid)
            except Exception:
                pass                     # caught up at the collection's next scan
            finally:
                library.close()          # this thread's connection
        if ids:
            # A daemon thread: a drive that hangs must not keep the program
            # from closing.  (Library writes one collection.json at a time.)
            self._sync_thread = threading.Thread(target=work, name="lib-sync", daemon=True)
            self._sync_thread.start()

    def _finish_sync(self, timeout):
        """Write out what is pending, and wait for it (not forever)."""
        self._sync_collections()
        if self._sync_thread is not None:
            self._sync_thread.join(timeout)

    def _on_status_clicked(self, status):
        uids = self._selected_uids()
        if uids:
            self._library.set_status(uids, status)
            self._apply(uids, status=status)

    def _on_star_clicked(self, checked):
        uids = self._selected_uids()
        if uids:
            self._library.set_flagged(uids, checked)
            self._apply(uids, flagged=bool(checked))

    def _save_tags(self):
        uid = self._detail_uid
        if self._filling or uid is None:
            return
        i = self.model.row_of(uid)
        if i < 0 or self.model.rows[i]['tags'] == self.tags.text().strip():
            return
        saved = self._library.set_tags(uid, self.tags.text())
        self._apply([uid], tags=saved)
        if not self.tags.hasFocus():
            self.tags.setText(saved)

    def _on_memo_changed(self):
        if not self._filling and self._detail_uid is not None:
            self._memo_timer.start()

    def _save_memo(self):
        self._memo_timer.stop()
        uid = self._detail_uid
        if uid is None:
            return
        i = self.model.row_of(uid)
        text = self.memo.toPlainText()
        if i < 0 or self.model.rows[i]['comment'] == text:
            return
        self._library.set_comment(uid, text)
        self._apply([uid], comment=text)

    # the fields of a research or teaching collection
    def _show_fields(self, rows):
        rid = self.model.collection
        shown = None if rid is None else (rid, sorted(r['study_uid'] for r in rows))
        same = shown == self._fields_of
        if not same:
            self._save_fields()
            self._fields_of = shown
        if rid is None:
            return
        here = [r['fields'].get(rid, {}) for r in self.model.rows
                if any(x == rid for x, _n in r['locations'])]
        self.fields.set_used({
            f: sorted({s[f] for s in here if s.get(f)}, key=_natural_key) for f in _FIELDS_FOR_MANY})
        self.fields.fill([r['fields'].get(rid, {}) for r in rows], keep_edited=same)

    def _on_fields_edited(self, chosen):
        if chosen:
            self._save_fields()
        else:
            self._fields_timer.start()

    def _save_fields(self):
        self._fields_timer.stop()
        changes = self.fields.changes()
        if not changes or self._fields_of is None:
            return
        rid, uids = self._fields_of
        rows = [self.model.rows[i] for i in map(self.model.row_of, uids) if i >= 0]
        changes = {f: text for f, text in changes.items()
                   if any(r['fields'].get(rid, {}).get(f, '') != text for r in rows)}
        uids = [r['study_uid'] for r in rows]
        if changes and rid in self._roots:
            self._library.set_fields(rid, uids, changes)
        self.fields.stored()             # not before: if that failed it is tried again
        if not changes or rid not in self._roots:
            return
        for r in rows:
            fields = {**r['fields'].get(rid, {}), **changes}
            r['fields'][rid] = {f: text for f, text in fields.items() if text}
        self._apply(uids)

    def _flush_edits(self):
        """Save what is still pending for the study being left."""
        self._save_fields()
        if self._memo_timer.isActive():
            self._save_memo()
        if self._detail_uid is not None and self.tags.isModified():
            self._save_tags()
            self.tags.setModified(False)

    # ── series strip and thumbnails ───────────────────────────
    def _thumb_file(self, series_uid, grey=False):
        """grey: the name used up to v4.7, when all thumbnails were in shades of grey."""
        name = hashlib.sha1(series_uid.encode('utf-8', 'replace')).hexdigest()[:24]
        return os.path.join(self._thumbs_dir, name + ('.png' if grey else '-c.png'))

    def _set_series(self, row):
        rid, online = None, False
        if row is not None:
            prefer = self._view[1] if self._view[0] in ('root', 'dir') else None
            rid = self._library.pick_root(row['locations'], prefer)
            online = rid is not None
            if not online:
                rid = row['locations'][0][0]  # still list the series, from the index
        sig = None if row is None else (row['study_uid'], rid, online,
                                        row['n_series'], row['n_images'])
        if sig == self._series_sig:
            return                            # same study, nothing changed
        self._series_sig = sig
        self._thumb_gen += 1
        # A read that has begun cannot be stopped: keep track of it (_discard).
        self._thumb_jobs = [f for f in self._thumb_jobs if not f.cancel() and f.running()]
        self.series.clear()
        if row is None:
            return
        gen = self._thumb_gen
        for s in self._library.series_of(row['study_uid'], rid):
            num = '' if s['number'] is None else f"[{s['number']}] "
            label = f"{num}{s['description'] or s['modality'] or ''}".strip()
            it = QListWidgetItem(QIcon(self._blank), label or '—')
            it.setData(Qt.ItemDataRole.UserRole, s['series_uid'])
            it.setToolTip(f"{label}\n{self._tr('lib_n_images').format(n=s['n_images'])}"
                          f"  {s['modality']}")
            self.series.addItem(it)
            pix = QPixmap(self._thumb_file(s['series_uid']))      # (null if there is no such file)
            if not pix.isNull():
                it.setIcon(QIcon(pix))
                continue
            old = QPixmap(self._thumb_file(s['series_uid'], grey=True))
            if not old.isNull():
                it.setIcon(QIcon(old))                            # until the new one is made
            if online:
                fut = self._thumb_pool.submit(_thumbnail, s['mid_path'])
                fut.add_done_callback(
                    lambda f, gen=gen, uid=s['series_uid']: self._thumb_done(f, gen, uid))
                self._thumb_jobs.append(fut)

    def _thumb_done(self, fut, gen, series_uid):
        # Runs on a pool thread: only hand the bytes to the GUI thread.
        if fut.cancelled():
            return
        try:
            raw = fut.result()
        except Exception:
            raw = None
        try:
            self._thumb_ready.emit(gen, series_uid, raw)
        except RuntimeError:
            pass                              # page already destroyed

    def _on_thumb_ready(self, gen, series_uid, raw):
        if raw is None:
            return
        pix = QPixmap.fromImage(as_image(raw)).scaled(
            THUMB_PX, THUMB_PX, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
        try:
            os.makedirs(self._thumbs_dir, exist_ok=True)
            if pix.save(self._thumb_file(series_uid), 'PNG'):
                os.remove(self._thumb_file(series_uid, grey=True))
        except OSError:
            pass
        if gen != self._thumb_gen:
            return
        for i in range(self.series.count()):
            it = self.series.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == series_uid:
                it.setIcon(QIcon(pix))
                break

    def _trim_thumbs(self):
        """Keep the thumbnail folder from growing without bound."""
        try:
            files = [e for e in os.scandir(self._thumbs_dir) if e.name.endswith('.png')]
            if len(files) <= _THUMB_KEEP:
                return
            files.sort(key=lambda e: e.stat().st_mtime)
            for e in files[:len(files) - _THUMB_TRIM_TO]:
                os.remove(e.path)
        except OSError:
            pass

    # ── opening ───────────────────────────────────────────────
    def open_selected(self):
        """Enter on the list: every selected study opens in a viewer tab of its
        own.  The one with the keyboard focus goes last, so it ends up shown."""
        rows = self._selected_rows()
        current = self._current_row()
        if current is None or len(rows) <= 1:
            self.open_current()
            return
        self._flush_edits()
        others = [r for r in rows if r is not current]
        for row in others[:_OPEN_MANY_MAX - 1] + [current]:
            self._open_row(row)
        if len(others) > _OPEN_MANY_MAX - 1:
            self.message.emit(self._tr('lib_msg_open_many').format(n=_OPEN_MANY_MAX))

    def open_current(self, series_uid=''):
        self._flush_edits()
        row = self._current_row()
        if row is not None:
            self._open_row(row, series_uid)

    def _open_row(self, row, series_uid=''):
        prefer = self._view[1] if self._view[0] in ('root', 'dir') else None
        rid = self._library.pick_root(row['locations'], prefer)
        if rid is not None and not self._library.check_root(rid):
            self.reload()                     # unplugged since the last scan
            rid = None
        if rid is None:
            self.message.emit(self._tr('lib_msg_offline').format(
                name=', '.join(self._root_name(r) for r, _n in row['locations'])))
            return
        paths = self._library.study_files(row['study_uid'], rid)
        if not paths:
            return
        uid = row['study_uid']
        self._library.mark_opened(uid)
        if row['status'] == STATUS_UNREAD:
            self._apply([uid], status=STATUS_ACTIVE)
            if uid == self._detail_uid:
                self._check_status(STATUS_ACTIVE)
        self.open_files.emit(paths, f"study:{uid}@{rid}", series_uid)

    def _study_folder(self, row):
        prefer = self._view[1] if self._view[0] in ('root', 'dir') else None
        rid = self._library.pick_root(row['locations'], prefer)
        if rid is None:
            return None
        paths = self._library.study_files(row['study_uid'], rid)
        if not paths:
            return None
        try:
            return os.path.commonpath([os.path.dirname(p) for p in paths])
        except ValueError:
            return os.path.dirname(paths[0])

    def _reveal_current(self):
        row = self._current_row()
        folder = self._study_folder(row) if row else None
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _study_menu(self, pos):
        if self._current_row() is None:
            return
        tr = self._tr
        row = self._current_row()
        menu = QMenu(self)
        a_open = menu.addAction(tr('lib_open'))
        a_open.setEnabled(row['online'])
        menu.addSeparator()
        acts = {}
        for st in (STATUS_UNREAD, STATUS_ACTIVE, STATUS_DONE):
            acts[menu.addAction(f"{tr('lib_status')}: {tr(_STATUS_KEYS[st])}")] = st
        a_star = menu.addAction(tr('lib_star'))
        a_star.setCheckable(True)
        a_star.setChecked(row['flagged'])
        menu.addSeparator()
        targets, a_out = self._collection_actions(menu)
        menu.addSeparator()
        a_export = menu.addAction(tr('lib_ex_menu'))
        a_export.setEnabled(any(r['online'] for r in self._selected_rows()))
        a_reveal = menu.addAction(tr('lib_reveal'))
        a_reveal.setEnabled(row['online'])
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen in targets:
            uids = self._selected_uids()
            if targets[chosen] is None:
                self.new_collection_dialog(uids)
            else:
                self.add_to_collection(uids, targets[chosen])
            return
        if chosen is a_out:
            self.take_out_dialog(self._viewed_collection(), self._selected_uids())
            return
        if chosen is a_open:
            self.open_selected()
        elif chosen in acts:
            self._on_status_clicked(acts[chosen])
            self._check_status(acts[chosen])
        elif chosen is a_star:
            self._on_star_clicked(a_star.isChecked())
            self.star_btn.setChecked(a_star.isChecked())
        elif chosen is a_export:
            self.export_studies_dialog(self._selected_uids())
        elif chosen is a_reveal:
            self._reveal_current()

    def _series_menu(self, pos):
        item = self.series.itemAt(pos)
        if item is None or not self._series_sig[2]:            # its drive is not there
            return
        study, rid = self._series_sig[:2]
        series = item.data(Qt.ItemDataRole.UserRole) or ''
        menu = QMenu(self)
        a_open = menu.addAction(self._tr('lib_open'))
        a_export = menu.addAction(self._tr('lib_ex_series'))
        chosen = menu.exec(self.series.viewport().mapToGlobal(pos))
        if chosen is a_open:
            self.open_current(series)
        elif chosen is a_export:
            self.export_studies_dialog([study], rid, series)

    # ── collections ───────────────────────────────────────────
    def _collection_actions(self, menu):
        """'Add to collection >' with every collection, and 'Take out' when the
        list shows one -> ({action: collection id, None = a new one}, action)."""
        tr = self._tr
        shown = self._viewed_collection()
        sub = menu.addMenu(tr('lib_cl_add_to'))
        targets = {}
        for root in self._roots.values():
            if root['kind'] != 'folder':
                a = sub.addAction(self._marked_name(root).replace('&', '&&'))
                a.setEnabled(root['online'] and root['id'] != shown)
                targets[a] = root['id']
        if targets:
            sub.addSeparator()
        targets[sub.addAction(tr('lib_cl_add_new'))] = None
        a_out = None
        if shown is not None:
            a_out = menu.addAction(tr('lib_cl_take_out'))
            a_out.setEnabled(self._roots[shown]['online'] and not self.copier.busy_with(shown))
        return targets, a_out

    def _warn(self, text):
        self._tell(text, self._tr('lib_collections'), True)

    def _tell(self, text, title, trouble, reveal=None):
        """Something the user has to know about, and may not be looking at the
        window for: a message box that waits, without holding anything up.
        reveal: as for _LeftOutDialog."""
        box = QMessageBox(QMessageBox.Icon.Warning if trouble else QMessageBox.Icon.Information,
                          title, text, QMessageBox.StandardButton.Ok, self)
        if reveal:
            box.addButton(reveal[0], QMessageBox.ButtonRole.ActionRole).clicked.connect(reveal[1])
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()

    def _collection_home(self):
        """Where new collections go -> (where the last one went or, if that
        place is gone, the default one; the place that is gone or '')."""
        last = self._library.setting('collection_home') or ''
        if last and os.path.isdir(last):
            return last, ''
        home = _default_collection_home()
        return home, last if last != home else ''

    def new_collection(self, name, home, anon=None, purpose='general'):
        """Make an empty collection -> (its id or None, what went wrong).
        anon: (prefix, what happens to dates) for one of de-identified copies."""
        tr = self._tr
        try:
            rid = (self._library.create_collection(name, home, purpose=purpose) if anon is None
                   else self._library.create_anonymous(name, home, *anon, purpose=purpose))
        except FileExistsError:
            return None, tr('lib_cl_exists')
        except ValueError:
            return None, tr('lib_cl_bad_name')
        except (OSError, sqlite3.Error) as exc:
            return None, tr('lib_cl_failed').format(
                error=getattr(exc, 'strerror', None) or type(exc).__name__)
        self._library.set_setting('collection_home', home)
        self.reload()
        self.message.emit(tr('lib_cl_msg_made').format(name=name))
        return rid, ''

    def set_purpose(self, rid, purpose):
        """Change what a collection is for, and with it the fields shown."""
        self._flush_edits()
        self._library.set_purpose(rid, purpose)
        self.reload()
        self._sync_later([rid])

    def new_collection_dialog(self, uids=(), name='', anonymous=False, purpose='general',
                              source=None):
        """Ask for a name; studies given go into the new collection, from the
        folder or collection `source` as in add_to_collection."""
        self._flush_edits()                 # what was just typed goes along
        source = self._viewed_root() if source is None else source
        made = []

        def create(*what):
            rid, problem = self.new_collection(*what)
            made.append(rid)
            return problem
        home, lost = self._collection_home()
        dlg = _NewCollectionDialog(self._tr, home, create, self, name, anonymous, lost, purpose,
                                   self._library.purposes_entered(source, uids))
        if dlg.exec() == QDialog.DialogCode.Accepted and uids:
            self.add_to_collection(list(uids), made[-1], source)

    def add_to_collection(self, uids, rid, source=None):
        """Copy studies into a collection, in the background: from the folder
        or collection `source` (None = the one the list shows) if they are
        there.  De-identified copies also get what was entered for them there."""
        tr = self._tr
        if not self._is_collection(rid):
            return
        if not self._library.check_root(rid):
            self.reload()
            self.message.emit(tr('lib_msg_root_offline').format(name=self._root_name(rid)))
            return
        self._flush_edits()                 # what was just typed goes along
        prefer = self._viewed_root() if source is None else source
        plans, there, offline = [], False, []
        for uid in uids:
            i = self.model.row_of(uid)
            if i < 0:
                continue
            others = [x for x in self.model.rows[i]['locations'] if x[0] != rid]
            source = self._library.pick_root(others, prefer)
            if source is not None and not self._library.check_root(source):
                source = None
            if source is None:
                there = there or not others       # it is only in this collection
                offline += [self._root_name(r) for r, _n in others]
                continue
            try:
                plan = self._library.copy_plan(rid, uid, source, prefer)
            except NoLinkingKey:
                self._warn(tr('lib_an_nokey').format(name=self._root_name(rid)))
                return
            if plan is not None:
                plan['from'] = uid, source, prefer        # to make it again: _add_reviewed
                plans.append(plan)
        if offline:
            self.message.emit(tr('lib_msg_offline').format(name=', '.join(dict.fromkeys(offline))))
        elif there and not plans:
            self.message.emit(tr('lib_cl_msg_there'))
        if plans:
            self.copier.enqueue(rid, plans)

    def _on_copy_progress(self, rid, done, total):
        self._copy_text = self._tr('lib_cl_copying').format(
            name=self._root_name(rid), done=f"{done:,}", total=f"{total:,}")
        self._show_work()

    def _on_copied(self, rid, res):
        tr, name = self._tr, self._root_name(rid)
        self._copy_text = ''
        self._show_work()
        carried, held_back = res.get('carried'), res.get('held_back')
        self._log("[LIBRARY] copy to collection #{}: {} new, {} there, {} failed{}{}{}{}{}{}".format(
            rid, res['new'], res['old'], res['failed'],
            f", {len(res['review'])} to look at" if res.get('review') else "",
            f", {sum(n for *_x, n in res['skipped'])} left out" if res.get('skipped') else "",
            f", fields of {carried} studies" if carried else "",
            f", {len(held_back)} fields held back" if held_back else "",
            "  [stopped]" if res['cancelled'] else "",
            f"  [error: {res['error']}]" if res['error'] else ""))
        if rid not in self._roots:
            return
        self._after_copy.add(rid)
        self.rescan([rid])
        if res.get('review') and not (res['cancelled'] or res['error']):
            self._review(rid, res)
        else:
            self._tell_copied(rid, self._together(res.get('before'), res))

    def _review(self, rid, res):
        """Show the ultrasound images that somebody has to look at, then add
        those that were approved.  What became of all is told once, at the end."""
        dlg = ReviewDialog(self._tr, res['review'], self._who, self.copier.executor, self)

        def done(_result):
            self._thumb_jobs += dlg.reading()
            left = {}
            for about in dlg.left_out():
                key = id(about['plan']), about['series']
                left.setdefault(key, [about['plan'], about['series'], 'refused', 0])[3] += 1
            res['skipped'] += [tuple(x) for x in left.values()]
            res['failed'] += dlg.unreadable()
            approved = dlg.approved()
            dlg.deleteLater()
            if not self._add_reviewed(rid, approved, res):
                self._tell_copied(rid, res)
        dlg.finished.connect(done)
        dlg.open()

    def _add_reviewed(self, rid, approved, before):
        """Copy ultrasound images that were looked at -> whether there are any.
        approved: as from ReviewDialog.  The plans are made again: meanwhile the
        number of a patient none of whose images were in may have gone to
        another one.  Images that the library no longer has where they were (a
        folder was moved, and read again) count as failed."""
        studies = {}
        for about, look in approved:
            studies.setdefault(about['plan']['from'], {})[about['file']['path']] = look
        plans = []
        for (uid, source, prefer), looks in studies.items():
            plan = self._library.copy_plan(rid, uid, source, prefer) or {'files': ()}
            files = [f for f in plan['files'] if f['path'] in looks]
            before['failed'] += len(looks) - len(files)
            if files:
                plan.update({'files': files, 'from': (uid, source, prefer), 'reviewed': looks})
                plans.append(plan)
        if plans:
            self.copier.enqueue(rid, plans, before)
        return bool(plans)

    @staticmethod
    def _together(first, second):
        """The results of the two rounds in which ultrasound images are copied."""
        if first is None:
            return second
        none = {'new': 0, 'old': 0, 'failed': 0, 'carried': 0, 'skipped': [], 'held_back': []}
        return {**second, **{k: first.get(k, zero) + second.get(k, zero) for k, zero in none.items()}}

    def _tell_copied(self, rid, res):
        tr, name = self._tr, self._root_name(rid)
        carried, held_back = res.get('carried'), res.get('held_back')
        new, warn = f"{res['new']:,}", self._warn
        failed = 'lib_an_failed' if self._is_anonymous(rid) else 'lib_cl_msg_failed'
        if res['error'] == 'space':
            text = tr('lib_cl_msg_space').format(
                name=name, need=_fmt_bytes(res['need']), free=_fmt_bytes(res['free']))
        elif res['error']:
            text = tr('lib_cl_msg_error').format(name=name, error=res['error'])
        elif res['cancelled']:
            text, warn = tr('lib_cl_msg_stopped').format(name=name, new=new), self.message.emit
        elif res['failed']:
            text = tr(failed).format(name=name, failed=f"{res['failed']:,}", new=new)
        else:
            text = tr('lib_cl_msg_copied').format(name=name, new=new, old=f"{res['old']:,}")
            warn = self.message.emit
        if carried and warn != self._warn:
            text += '  —  ' + tr('lib_an_carried').format(n=f"{carried:,}")
        parts = []
        if res.get('skipped'):
            parts.append((
                tr('lib_an_left_title'),
                [tr('lib_an_left').format(
                    name=name, new=new, n=f"{sum(n for *_x, n in res['skipped']):,}")],
                tr('lib_an_left_head').split('|'), (290, 180, 80),
                [self._left_out_row(*x) for x in res['skipped']], tr('lib_an_look')))
        if held_back:
            parts.append((
                tr('lib_an_kept_title'),
                [tr('lib_an_kept').format(name=name, n=f"{len(held_back):,}")],
                tr('lib_an_kept_head').split('|'), (110, 290, 110),
                [(plan['code'], self._who(plan), tr(f'lib_f_{field}'),
                  ',  '.join(words) or tr('lib_an_kept_unread'))
                 for plan, field, words in held_back], tr('lib_an_look_text')))
        in_window = parts and (warn == self._warn or res['cancelled'])
        if in_window:
            parts[0][1].insert(0, text)
        if parts:
            _LeftOutDialog(parts, self).open()
        if not res.get('skipped') and not in_window:
            warn(text)

    @staticmethod
    def _who(plan):
        who, pid, day = plan['who']
        return '  '.join(x for x in (who, f"({pid})" if pid else '', _fmt_day(day or '')) if x)

    def _left_out_row(self, plan, series, why, n, reasons='lib_an_r_'):
        number, desc = plan['labels'][series]
        return (self._who(plan),
                '  '.join(x for x in ('' if number is None else str(number), desc) if x),
                f"{n:,}", self._tr(reasons + why))

    # ── export of studies ─────────────────────────────────────
    def _export_plans(self, uids, source=None, series=''):
        """Library.export_plan() of studies, or of one series of them, from
        the folder or collection `source` if they are there."""
        plans, online = [], {}
        for uid in uids:
            i = self.model.row_of(uid)
            if i < 0:
                continue
            places = self.model.rows[i]['locations']
            for rid, _n in places:
                if rid not in online:             # asked once, not for every study
                    online[rid] = self._library.check_root(rid)
            rid = self._library.pick_root([x for x in places if online[x[0]]], source)
            plan = self._library.export_plan(uid, rid) if rid is not None else None
            if plan is not None and series:
                plan['series'] = [s for s in plan['series'] if s['uid'] == series]
            if plan is not None and plan['series']:
                plans.append(plan)
        return plans

    def export_studies_dialog(self, uids, source=None, series=''):
        """Ask how and where to write studies, then do it in the background."""
        tr = self._tr
        self._flush_edits()                       # the subject number names a folder
        source = self._viewed_root() if source is None else source
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            plans = self._export_plans(uids, source, series)
        finally:
            QApplication.restoreOverrideCursor()
        if not plans:
            self.reload()                         # unplugged since the last scan
            self.message.emit(tr('lib_msg_offline').format(name=', '.join(dict.fromkeys(
                self._root_name(rid) for r in self.model.rows if r['study_uid'] in uids
                for rid, _n in r['locations']))))
            return
        home = self._library.setting('export_home') or ''
        if not os.path.isdir(home):
            home = os.path.dirname(_default_collection_home())
        base = self._root_name(source) if self._is_collection(source) else 'HwangViewer'

        def name_for(kind, home):
            """The first of 'Name_NIfTI_20261226', '..._2' etc. that is free."""
            stem = f"{hvc.safe_name(base, 40)}_{'DICOM' if kind == hve.DICOM else 'NIfTI'}_" \
                   f"{date.today():%Y%m%d}"
            name, n = stem, 2
            while os.path.lexists(os.path.join(home, name)):
                name, n = f'{stem}_{n}', n + 1
            return name

        def inside(folder):
            """In a collection: a study there would be taken for one of its own."""
            return any(self._is_collection(rid) and (
                os.path.normcase(folder) == os.path.normcase(root['path'])
                or _is_inside(folder, root['path'])) for rid, root in self._roots.items())

        def go(kind, folder, plans):
            self._library.set_setting('export_home', dlg.home)
            self._library.set_setting('export_kind', kind)
            self.export_studies(kind, folder, plans)
        dlg = _ExportDialog(tr, plans, home, self._library.setting('export_kind') or hve.DICOM,
                            not all(self._is_anonymous(p['source']) for p in plans),
                            len(uids) - len(plans), name_for, inside, go, self)
        dlg.exec()

    def export_studies(self, kind, folder, plans):
        """Write studies to a folder, in the background."""
        self.copier.export(kind, folder, plans)

    def _on_export_progress(self, done, total):
        self._copy_text = self._tr('lib_ex_working').format(done=f"{done:,}", total=f"{total:,}")
        self._show_work()

    def _on_exported(self, res):
        tr, kind, folder = self._tr, res['kind'], res['folder']
        self._copy_text = ''
        self._show_work()
        left = sum(n for *_x, n in res['skipped'])
        # Counts only: series names and paths can say who the patient is.
        self._log("[LIBRARY] export as {}: {} written, {} failed, {} left out{}{}{}".format(
            kind, res['new'], res['failed'], left, "  [stopped]" if res['cancelled'] else "",
            f"  [error: {res['error']}]" if res['error'] else "",
            "  [unfinished files remain]" if res['left'] else ""))
        n = f"{res['new']:,}"
        there = bool(res['new'] or kind == hve.NIFTI or res['left']) and os.path.isdir(folder)
        trouble = True
        if res['error'] == 'space':
            text = tr('lib_ex_space').format(need=_fmt_bytes(res['need']),
                                             free=_fmt_bytes(res['free']))
        elif res['error'] == 'taken':
            text = tr('lib_ex_taken')
        elif res['error']:
            text = tr('lib_ex_error').format(error=res['error'])
        elif res['cancelled']:
            text = tr('lib_ex_stopped_nifti' if kind == hve.NIFTI and res['new']
                      else 'lib_ex_stopped' if res['left']
                      else 'lib_ex_stopped_dicom').format(n=n, path=folder)
            if not res['left']:
                self.message.emit(text)
                return
        elif not res['new']:
            text = tr('lib_ex_nothing')
        else:
            text, trouble = tr(f'lib_ex_done_{kind}').format(n=n, path=folder), False
        early = res['error'] or res['cancelled']
        if res['failed'] and not early:
            text, trouble = '\n\n'.join((text, tr('lib_ex_failed').format(
                failed=f"{res['failed']:,}"))), True
        if res['left']:
            text, trouble = '\n\n'.join((text, tr('lib_ex_remains').format(
                path=_some(res['left'])))), True
            self._library.export_told(folder)
        reveal = None
        if there and (kind == hve.NIFTI or res['left'] or not res['error']):
            reveal = (tr('lib_reveal'),
                      lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
        if left and not early:
            _LeftOutDialog([(
                tr('lib_ex_left_title'), [text, tr('lib_ex_left').format(n=f"{left:,}")],
                tr('lib_an_left_head').split('|'), (290, 220, 80),
                [self._left_out_row(*x, 'lib_ex_r_') for x in res['skipped']],
                tr(f'lib_ex_look_{kind}'))], self, reveal).open()
        else:
            self._tell(text, tr('lib_ex_title'), trouble, reveal)

    # ── tables to save: who is who, and the studies of a collection ──
    def _ask_table(self, title, name, names=True):
        """Ask where to save a table -> the path or ''.  names: it says who the
        patients are."""
        tr = self._tr
        kinds = {"Excel (*.xlsx)": '.xlsx', "CSV (*.csv)": '.csv'}
        kind = next(iter(kinds))
        path = os.path.join(os.path.dirname(_default_collection_home()),
                            hvc.safe_name(name, 60) + kinds[kind])
        while True:
            path, kind = QFileDialog.getSaveFileName(self, title, path, ';;'.join(kinds), kind)
            if not path:
                return ''
            stem, ext = os.path.splitext(path)
            if ext.lower() == kinds.get(kind, ext.lower()):
                break
            # The name does not fit the kind that was chosen: the kind counts.
            path = (stem if ext.lower() in kinds.values() else path) + kinds[kind]
            if not os.path.exists(path):
                break                       # else ask again, for the other name
        if names and hvc.synced_folder(path) and QMessageBox.question(
                self, title, tr('lib_tb_synced'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return ''
        return path

    def _save_table(self, path, rows, names=True):
        """Write rows, the first of them the heading, to a file, .xlsx or else
        CSV -> whether it worked."""
        tr = self._tr
        if names and any(self._is_anonymous(r) and _is_inside(os.path.abspath(path), root['path'])
                         for r, root in self._roots.items()):
            self._warn(tr('lib_tb_inside'))
            return False
        try:
            if path.lower().endswith('.xlsx'):
                data = hv_xlsx.workbook(rows)
                with open(path, 'wb') as f:
                    f.write(data)
            else:
                with open(path, 'w', encoding='utf-8-sig', newline='') as f:  # Excel needs the mark
                    csv.writer(f).writerows([hv_xlsx.csv_cell(v) for v in row] for row in rows)
        except PermissionError:
            self._warn(tr('lib_tb_open'))
            return False
        except OSError as exc:
            self._warn(tr('lib_tb_failed').format(error=exc.strerror or type(exc).__name__))
            return False
        return True

    def linking_table_dialog(self, rid):
        path = self._ask_table(self._tr('lib_an_table_title'),
                               self._tr('lib_an_table_name').format(name=self._roots[rid]['name']))
        if path:
            self.save_linking_table(rid, path)

    def save_linking_table(self, rid, path):
        """Write which number is which patient to a file -> whether it was."""
        tr = self._tr
        try:
            table = self._library.linking_table(rid)
        except NoLinkingKey:
            self._warn(tr('lib_an_nokey').format(name=self._root_name(rid)))
            return False
        saved = self._save_table(path, [tr('lib_an_table_head').split('|')] + [
            [code, pid, who, _fmt_day(birth), _fmt_day(day), _fmt_day(moved)] + rest
            for code, pid, who, birth, day, moved, *rest in table])
        if saved:
            self.message.emit(tr('lib_an_table_done').format(path=path))
        return saved

    def list_dialog(self, rid):
        path = self._ask_table(self._tr('lib_cl_list_title'),
                               self._tr('lib_cl_list_name').format(name=self._roots[rid]['name']),
                               names=not self._is_anonymous(rid))
        if path:
            self.save_list(rid, path)

    def save_list(self, rid, path):
        """Write a collection's studies, with what was entered for them, to a
        file -> whether it was."""
        self._flush_edits()
        names = not self._is_anonymous(rid)
        saved = self._save_table(path, self._list_of(rid), names)
        if saved:
            self.message.emit(self._tr('lib_cl_list_names' if names else 'lib_cl_list_done')
                              .format(path=path))
        return saved

    def _list_of(self, rid):
        """The rows of that table.  All of the collection, whatever the list
        shows; a de-identified copy has a number for its patient, and no more."""
        tr, anonymous = self._tr, self._is_anonymous(rid)
        fields = [f for f in hvc.FIELDS.get(self._roots[rid]['purpose'], ())
                  if not (anonymous and f == 'subject')]
        patient, pid, *image, accession, n_series, n_images = tr('lib_cl_list_head').split('|')
        table = [[patient, *([] if anonymous else [pid]), *image, *([] if anonymous else [accession]),
                  n_series, n_images, *(tr(f'lib_f_{f}') for f in fields),
                  tr('lib_status'), '★', tr('lib_tags'), tr('lib_memo'), 'Study UID']]
        rows = [r for r in self.model.rows if any(x == rid for x, _n in r['locations'])]
        entered = {r['study_uid']: r['fields'].get(rid, {}) for r in rows}

        def order(r):
            subject = '' if anonymous else entered[r['study_uid']].get('subject', '')
            return (not subject, _natural_key(subject), _natural_key(r['patient_name']),
                    r['patient_id'], r['study_date'], r['study_time'])
        for r in sorted(rows, key=order):
            mine = entered[r['study_uid']]
            if mine.get('decision') != 'exclude':          # not shown then either
                mine = {**mine, 'reason': ''}
            age = int(r['age']) if r['age'].isdecimal() else r['age']       # '6M' stays
            table.append([
                r['patient_name'], *([] if anonymous else [r['patient_id']]), r['sex'], age,
                r['date_fmt'], r['mod_text'], r['description'],
                *([] if anonymous else [r['accession']]),
                r['n_series'], dict(r['locations'])[rid],
                *(_choice_text(tr, f, mine.get(f, '')) for f in fields),
                tr(_STATUS_KEYS[r['status']]), '★' if r['flagged'] else '',
                r['tags'], r['comment'], r['study_uid']])
        return table

    def _only_here(self, rid, uids):
        """How many of the studies are in no other registered place.  Looked up
        on disk: the originals may have been deleted since the last scan."""
        # a de-identified copy has another UID than its original
        originals = self._library.originals(rid) if self._is_anonymous(rid) else {}
        def there(uid, r):
            files = self._library.study_files(uid, r)
            return not self._library.check_root(r) or any(os.path.exists(p) for p in files[:1])
        n = 0
        for uid in uids:
            if self.model.row_of(uid) < 0:
                continue
            i = self.model.row_of(originals.get(uid, uid))
            n += i < 0 or not any(there(originals.get(uid, uid), r)
                                  for r, _n in self.model.rows[i]['locations'] if r != rid)
        return n

    def take_out_dialog(self, rid, uids):
        tr = self._tr
        if rid is None or not uids:
            return
        text = tr('lib_cl_take_out_confirm').format(name=self._root_name(rid), n=len(uids))
        only = self._only_here(rid, uids)
        if only:
            text += '\n\n' + tr('lib_cl_only_copy').format(n=only)
        if QMessageBox.question(
                self, tr('lib_cl_take_out'), text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            self.take_out(rid, uids)

    def take_out(self, rid, uids):
        """Send a collection's copies of these studies to the recycle bin."""
        if self.copier.busy_with(rid):
            return False
        self._flush_edits()
        library = self._library

        def work(to_bin):
            ok = True
            for uid in uids:
                if all(to_bin(p) for p in library.trash_list(rid, uid)):
                    library.forget_copy(rid, uid)
                else:
                    ok = False
            return ok
        return self._discard(rid, uids, work)

    def _discard(self, rid, uids, work):
        """Run work(to_bin), which sends the copies of these studies to the
        recycle bin with to_bin(path) -> whether all of them went.

        Windows does not move a file that is open.  Reads of our own are waited
        for: the thumbnails here, and in the viewer the slices read ahead.  For
        others (a virus scanner) a refused move is tried again a few times;
        that time is for all of the studies together, because where there is
        no recycle bin every one of them is refused."""
        name = self._root_name(rid)
        waits = iter(_BIN_WAITS)

        def to_bin(path):
            while not self._trash(path):
                pause = next(waits, None)
                if pause is None or not os.path.lexists(path):
                    return False
                time.sleep(pause)
            return True
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._set_series(None)            # filled again by reload()
            reading = list(self._thumb_jobs)
            self.copies_leaving.emit([f"study:{uid}@{rid}" for uid in uids], reading)
            wait_for(reading, timeout=_READ_WAIT)
            ok = self._paused(lambda: work(to_bin))
        finally:
            QApplication.restoreOverrideCursor()
        self.reload()
        if not ok:
            self._warn(self._tr('lib_cl_msg_trash_failed').format(name=name))
            self.rescan([rid])
        return ok

    def delete_collection_dialog(self, rid):
        tr, root = self._tr, self._roots[rid]
        text = tr('lib_cl_delete_confirm').format(
            name=root['name'], n=root['n_studies'], path=root['path'])
        only = self._only_here(rid, [r['study_uid'] for r in self.model.rows
                                     if any(x == rid for x, _n in r['locations'])])
        if only:
            text += '\n\n' + tr('lib_cl_only_copy').format(n=only)
        # The fields are in collection.json and in this library, which forgets
        # them along with the collection.
        self._flush_edits()
        unwritten = self._library.unwritten_fields(rid)
        if unwritten and not self._library.sync_collection(rid):
            text += '\n\n' + tr('lib_cl_unwritten').format(n=unwritten)
        box = QMessageBox(QMessageBox.Icon.Question, tr('lib_cl_delete'), text,
                          QMessageBox.StandardButton.Cancel, self)
        b_trash = box.addButton(tr('lib_cl_to_trash'), QMessageBox.ButtonRole.DestructiveRole)
        b_trash.setEnabled(root['online'])
        b_list = box.addButton(tr('lib_remove'), QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is b_trash:
            self.delete_collection(rid)
        elif box.clickedButton() is b_list:
            self.remove_folder(rid)

    def delete_collection(self, rid):
        """Send a collection, folder and all, to the recycle bin."""
        if self.copier.busy_with(rid) or not self._is_collection(rid):
            return False
        self._flush_edits()
        path = self._roots[rid]['path']

        def work(to_bin):
            if not to_bin(path):
                return False
            self._library.remove_root(rid)
            return True
        return self._discard(rid, [r['study_uid'] for r in self.model.rows
                                   if any(x == rid for x, _n in r['locations'])], work)

    # ── folders ───────────────────────────────────────────────
    def _paused(self, fn):
        """Run fn with no scan in progress, then resume scanning if one was."""
        was_busy = self.scanner.busy()
        self.scanner.stop(wait=True)
        try:
            return fn()
        finally:
            if was_busy:
                self.scanner.enqueue([r['id'] for r in self._library.roots()])

    def add_folder_dialog(self):
        path = QFileDialog.getExistingDirectory(self, self._tr('lib_add_folder_title'))
        if path:
            self.add_folders([path])

    def add_folders(self, paths):
        tr = self._tr
        new_ids, around = [], []
        for path in paths:
            found, more = hvc.collections_in(path)
            for folder in found:
                try:
                    rid, outcome, detail = self._paused(
                        lambda f=folder: self._library.adopt_collection(f))
                except (OSError, ValueError):
                    continue
                if outcome in ('exists', 'inside'):
                    self.message.emit(tr(f'lib_msg_{outcome}').format(name=detail))
                    continue
                new_ids.append(rid)
                around += self._library.folders_around(folder)
                self.message.emit(tr('lib_cl_msg_added').format(name=os.path.basename(folder)))
            if found and not more:
                continue                       # the folder collections are kept in
            rid, outcome, detail = self._paused(lambda p=path: self._library.add_root(p))
            name = os.path.basename(os.path.normpath(path)) or path
            if outcome == 'exists':
                self.message.emit(tr('lib_msg_exists').format(name=detail))
            elif outcome == 'inside':
                self.message.emit(tr('lib_msg_inside').format(name=detail))
            else:
                new_ids.append(rid)
                if outcome == 'merged':
                    self.message.emit(tr('lib_msg_merged').format(n=detail, name=name))
                else:
                    self.message.emit(tr('lib_msg_added').format(name=name))
        if new_ids:
            self._view = ('root', new_ids[-1])
            self.proxy.view = self._view
        self.reload()
        if new_ids:
            self.rescan(new_ids + [r for r in dict.fromkeys(around) if r not in new_ids])

    def rescan(self, root_ids=None):
        ids = list(root_ids) if root_ids is not None else list(self._roots)
        if ids:
            self.scanner.enqueue(ids)
            self._update_stack()

    def has_folders(self):
        return bool(self._roots)

    def start(self):
        """Called once after the window is up: refresh every folder's index,
        and tell what an export left behind that ended with the program."""
        self.rescan()
        left = self._library.unfinished_exports()
        if left:
            self._log("[LIBRARY] an export did not end before the program  [unfinished files remain]")
            self._tell(self._tr('lib_ex_died').format(path=_some(left)), self._tr('lib_ex_title'),
                       True, (self._tr('lib_reveal'), lambda: QDesktopServices.openUrl(
                           QUrl.fromLocalFile(os.path.dirname(left[0])))))

    def may_close(self):
        """Before the program ends: an export under way would be lost."""
        return not self.copier.busy_exporting() or QMessageBox.question(
            self, self._tr('lib_ex_title'), self._tr('lib_ex_quit'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes

    def shutdown(self):
        self._select_timer.stop()
        self._flush_edits()
        self.scanner.stop(wait=True, timeout=3.0)
        # The file in hand; the rest can be added again.  An export also deletes
        # what it has made, and tries for a while if another program has it open.
        self.copier.stop(wait=True, timeout=20.0 if self.copier.busy_exporting() else 5.0)
        self._finish_sync(5.0)
        self._thumb_pool.shutdown(wait=False, cancel_futures=True)

    def _source_menu(self, pos):
        item = self.tree.itemAt(pos)
        view = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if view and view[0] == 'saved':
            self._filter_menu(view[1], pos)
            return
        if not view or view[0] not in ('root', 'dir'):
            return
        root = self._roots.get(view[1])
        if root is None:
            return
        tr = self._tr
        copies = root['kind'] != 'folder'
        menu = QMenu(self)
        a_scan = menu.addAction(tr('lib_rescan'))
        a_reveal = menu.addAction(tr('lib_reveal'))
        a_reveal.setEnabled(root['online'])
        inside = [r['study_uid'] for r in self.model.rows if _StudyProxy.in_view(r, view, None)]
        a_export = menu.addAction(tr('lib_ex_menu'))
        a_export.setEnabled(bool(root['online'] and inside))
        a_rename = a_remove = a_anon = a_table = a_list = None
        purposes = {}
        if view[0] == 'root':                  # a subfolder is not registered itself
            menu.addSeparator()
            if self._is_anonymous(root['id']):
                a_table = menu.addAction(tr('lib_an_table'))
                a_table.setEnabled(bool(root['n_studies']))
            elif copies:
                a_anon = menu.addAction(tr('lib_an_from'))
                a_anon.setEnabled(bool(root['online'] and root['n_studies']))
            if copies:
                a_list = menu.addAction(tr('lib_cl_list'))
                a_list.setEnabled(bool(root['n_studies']))
                menu.addSeparator()
                sub = menu.addMenu(tr('lib_cl_purpose'))
                for purpose in hvc.PURPOSES:
                    a = sub.addAction(tr(f'lib_pp_{purpose}'))
                    a.setCheckable(True)
                    a.setChecked(purpose == root['purpose'])
                    purposes[a] = purpose
            a_rename = menu.addAction(tr('lib_rename'))
            a_remove = menu.addAction(tr('lib_cl_delete' if copies else 'lib_remove'))
            a_remove.setEnabled(not self.copier.busy_with(root['id']))
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is a_scan:
            self.rescan([root['id']])
        elif chosen is a_reveal:
            folder = root['path']
            if view[0] == 'dir':
                folder = os.path.join(folder, *view[2].split('/'))
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        elif chosen is a_export:
            self.export_studies_dialog(inside, root['id'])
        elif chosen is a_rename:
            name, ok = QInputDialog.getText(self, tr('lib_rename'), tr('lib_rename_label'),
                                            text=root['name'])
            if ok and name.strip():
                self._library.rename_root(root['id'], name)
                self.reload()
                self._sync_later([root['id']])
        elif chosen in purposes:
            self.set_purpose(root['id'], purposes[chosen])
        elif chosen is a_table:
            self.linking_table_dialog(root['id'])
        elif chosen is a_list:
            self.list_dialog(root['id'])
        elif chosen is a_anon:
            self.new_collection_dialog(
                inside,
                tr('lib_an_from_name').format(name=root['name']), True, root['purpose'],
                root['id'])
        elif chosen is a_remove and copies:
            self.delete_collection_dialog(root['id'])
        elif chosen is a_remove:
            if QMessageBox.question(
                    self, tr('lib_remove'),
                    tr('lib_remove_confirm').format(name=root['name'])
            ) == QMessageBox.StandardButton.Yes:
                self.remove_folder(root['id'])

    def _more_menu(self):
        tr = self._tr
        menu = QMenu(self)
        a_all = menu.addAction(tr('lib_rescan_all'))
        a_rebuild = menu.addAction(tr('lib_rebuild'))
        menu.addSeparator()
        a_export = menu.addAction(tr('lib_export'))
        a_import = menu.addAction(tr('lib_import'))
        menu.addSeparator()
        a_wipe = menu.addAction(tr('lib_wipe'))
        menu.addSeparator()
        menu.addAction(tr('lib_db_file').format(path=self._library.db_path)).setEnabled(False)
        for a in (a_all, a_rebuild, a_export):
            a.setEnabled(bool(self._roots))
        chosen = menu.exec(self.more_btn.mapToGlobal(self.more_btn.rect().topLeft()))
        if chosen is a_all:
            self.rescan()
        elif chosen is a_rebuild:
            self.rebuild_index()
        elif chosen is a_export:
            self.export_dialog()
        elif chosen is a_import:
            self.import_dialog()
        elif chosen is a_wipe:
            if QMessageBox.warning(
                    self, tr('lib_wipe'), tr('lib_wipe_confirm'),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel
            ) == QMessageBox.StandardButton.Yes:
                self.wipe_all()

    # ── export / import ───────────────────────────────────────
    def export_dialog(self):
        tr = self._tr
        folder = QFileDialog.getExistingDirectory(self, tr('lib_export_title'), self._export_dir)
        if not folder:
            return
        dest = os.path.join(folder, PORTABLE_NAME)
        in_use = os.path.normcase(os.path.abspath(dest)) == os.path.normcase(
            os.path.abspath(self._library.db_path))
        if os.path.exists(dest) and not in_use:
            if QMessageBox.question(
                    self, tr('lib_export'), tr('lib_export_overwrite').format(path=dest)
            ) != QMessageBox.StandardButton.Yes:
                return
        path = self.export_library(dest)
        if path:
            QMessageBox.information(self, tr('lib_export'),
                                    tr('lib_export_done').format(path=path))

    def export_library(self, dest):
        """Write a copy of the library to `dest` -> its path, or None."""
        self._flush_edits()
        try:
            path = self._library.export_to(dest)
        except ValueError:
            self.message.emit(self._tr('lib_msg_same_file'))
            return None
        except (OSError, sqlite3.Error) as exc:
            self.message.emit(self._tr('lib_msg_export_failed').format(error=exc))
            return None
        if self._export_dir and os.path.normcase(path) == os.path.normcase(
                os.path.join(os.path.abspath(self._export_dir), PORTABLE_NAME)):
            # This file is what the program opens from now on.  Carry on in it
            # at once, or what is entered until the next start would stay
            # behind in the library that was in use.
            try:
                self.use_library(Library(path, set_aside=False))
            except (OSError, sqlite3.Error) as exc:
                self.message.emit(self._tr('lib_msg_export_failed').format(error=exc))
                return None
            self.message.emit(self._tr('lib_msg_switched').format(path=path))
        else:
            self.message.emit(self._tr('lib_msg_exported').format(path=path))
        return path

    def use_library(self, library):
        """Continue in another library file (an exact copy of the one in use)."""
        self._flush_edits()
        self.scanner.stop(wait=True)
        self.copier.stop(wait=True)
        self._finish_sync(15.0)
        old, self._library = self._library, library
        self.scanner._library = self.copier._library = library
        old.close()
        self.reload()
        self.rescan()

    def import_dialog(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, self._tr('lib_import_title'), self._export_dir,
            "HwangViewer library (*.db);;*.* (*)")
        if path:
            self.import_library(path)

    def import_library(self, path):
        """Merge another library file into this one, then scan what it added."""
        self._flush_edits()
        try:
            res = self._paused(lambda: self._library.import_from(path))
        except ValueError as exc:
            same = os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                os.path.abspath(self._library.db_path))
            self.message.emit(self._tr('lib_msg_same_file') if same else
                              self._tr('lib_msg_import_failed').format(error=exc))
            return False
        except (OSError, sqlite3.Error) as exc:
            self.reload()                  # folders added before it failed are shown
            self.message.emit(self._tr('lib_msg_import_failed').format(error=exc))
            return False
        self.reload()
        self.message.emit(self._tr('lib_msg_imported').format(
            n=len(res['roots']), entries=res['entries']))
        if res['scan']:
            self.rescan(res['scan'])
        return True

    def remove_folder(self, root_id):
        """Take a folder off the list.  Its files are not touched."""
        self._flush_edits()
        if root_id in self._unsaved:           # it leaves with its latest entries
            self._library.sync_collection(root_id)
            self._unsaved.discard(root_id)
        # Taken off the list, a collection inside a registered folder is part of it.
        around = (self._library.folders_around(self._roots[root_id]['path'])
                  if self._is_collection(root_id) else [])
        self._paused(lambda: self._library.remove_root(root_id))
        self.reload()
        if around:
            self.rescan(around)

    def rebuild_index(self):
        """Throw the index away and read every folder again.  Status, stars,
        memos and tags are kept."""
        self._flush_edits()
        self.scanner.stop(wait=True)
        self._library.clear_index()
        self.reload()
        self.rescan()

    def wipe_all(self):
        """Erase everything the library stored on this PC: folder list, index,
        user entries, thumbnails.  DICOM files are not touched."""
        self._flush_edits()                    # collections keep theirs
        self._memo_timer.stop()
        self._detail_uid = None
        self.scanner.stop(wait=True)
        self.copier.stop(wait=True)
        self._finish_sync(15.0)
        self._library.wipe()
        try:
            for e in os.scandir(self._thumbs_dir):
                if e.name.endswith('.png'):
                    os.remove(e.path)
        except OSError:
            pass
        self._view = ('quick', 'all')
        self.proxy.view = self._view
        self.reload()

    # ── scan feedback ─────────────────────────────────────────
    def _root_name(self, rid):
        root = self._roots.get(rid)
        return root['name'] if root else ''

    def _on_scan_progress(self, rid, done, total):
        name = self._root_name(rid)
        if total <= 0:
            text = self._tr('lib_scan_listing').format(name=name)
        else:
            text = self._tr('lib_scan_reading').format(
                name=name, done=f"{done:,}", total=f"{total:,}")
        self._scan_text = text
        self._show_work()

    def _show_work(self):
        """What is going on in the background, under the list of folders."""
        text = '\n'.join(x for x in (self._copy_text, self._scan_text) if x)
        self.scan_label.setText(text)
        self.scan_box.setVisible(bool(text))

    def _stop_work(self):
        self.scanner.stop()
        self.copier.stop()

    def _on_root_done(self, rid, res):
        name = self._root_name(rid)
        # Counts only: folder names can carry patient names.
        self._log("[LIBRARY] scan folder #{}: {} files, {} read, {} added, {} removed, "
                  "{:.2f}s{}{}{}".format(
                      rid, res.get('files', 0), res.get('read', 0), res.get('added', 0),
                      res.get('removed', 0), res.get('seconds', 0.0),
                      "  [offline]" if res.get('offline') else "",
                      "  [stopped]" if res.get('cancelled') else "",
                      f"  [workers failed: {res['pool_error']}]" if res.get('pool_error')
                      else ("  [error]" if res.get('error') else "")))
        self.reload()
        if rid in self._after_copy:            # the copy has been reported
            self._after_copy.discard(rid)
        elif res.get('offline'):
            self.message.emit(self._tr('lib_msg_root_offline').format(name=name))
        elif res.get('added') or res.get('removed'):
            self.message.emit(self._tr('lib_msg_scan_done').format(
                name=name, added=f"{res['added']:,}", removed=f"{res['removed']:,}"))

    def _on_scan_idle(self):
        self._scan_text = ''
        self._show_work()
        self.reload()

    # ── keys, drops ───────────────────────────────────────────
    def _compose_search(self, commit, preedit):
        """Text from an input method (Hangul, kana, pinyin...) typed on the
        list goes to the end of the search box: what is finished (`commit`)
        for good, what is still being composed (`preedit`) until the next
        event replaces it.  The list is filtered while a syllable is composed."""
        text = self.search.text()
        if self._ime_tail and text.endswith(self._ime_tail):
            text = text[:-len(self._ime_tail)]
        text += commit + preedit
        self._ime_tail = preedit
        if commit and not preedit and self.window().focusWidget() is self.table:
            # Nothing is being composed any more: carry on in the search box,
            # as after a Latin letter.  Not earlier -- moving the focus while a
            # syllable is composed would break it up.  (Not at all when the
            # focus has gone elsewhere: that is what ended the composition.)
            # Before the text is set: if it matches nothing the list is hidden,
            # and the focus must not be on it then.
            self.search.setFocus()
        if text != self.search.text():
            self.search.setText(text)
        if not preedit:
            self._update_stack()      # the "no match" page was held back while composing

    def _ime_rect(self):
        """Where the search box's cursor is, in the list's coordinates: an
        input method puts its candidate window there."""
        r = self.search.cursorRect()
        return QRect(self.table.mapFromGlobal(self.search.mapToGlobal(r.topLeft())), r.size())

    def eventFilter(self, obj, ev):
        if obj is self.table.viewport():
            if ev.type() == QEvent.Type.Resize:
                self._fit_table()
            return False
        if obj is self.table:
            # A list with nothing to edit switches the input method off, so
            # the first Hangul key arrived as a Latin letter ("c" for "ㅊ").
            # Keep it on, and put what is composed into the search box.
            if ev.type() == QEvent.Type.InputMethodQuery:
                asked = ev.queries()
                if asked & Qt.InputMethodQuery.ImEnabled:
                    ev.setValue(Qt.InputMethodQuery.ImEnabled, True)
                if asked & Qt.InputMethodQuery.ImCursorRectangle:
                    ev.setValue(Qt.InputMethodQuery.ImCursorRectangle, self._ime_rect())
                ev.accept()
                return True
            if ev.type() == QEvent.Type.InputMethod:
                self._compose_search(ev.commitString(), ev.preeditString())
                ev.accept()
                return True
            if ev.type() == QEvent.Type.FocusIn:
                # No composition survives the list losing the focus; if its
                # last event never came, forget what was left of it.
                self._ime_tail = ''
        if ev.type() == QEvent.Type.KeyPress:
            key = ev.key()
            if obj is self.table:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.open_selected()
                    return True
                if key == Qt.Key.Key_Escape and self.search.text():
                    self.search.clear()
                    return True
                text = ev.text()
                plain = not (ev.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                               | Qt.KeyboardModifier.AltModifier
                                               | Qt.KeyboardModifier.MetaModifier))
                if plain and text and text.isprintable() and not text.isspace():
                    self.search.setFocus()        # start typing = start searching
                    self.search.insert(text)
                    return True
                if key == Qt.Key.Key_Backspace and plain and self.search.text():
                    self.search.setFocus()        # ...and take back what was typed here
                    self.search.backspace()
                    return True
            elif obj is self.search:
                # Only to a list that is shown.  Hidden behind "no studies
                # match" it would keep the request and take the focus later,
                # in the middle of typing, when the search matches again.
                listed = self.stack.currentWidget() is self.table
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if listed:
                        self.focus_list()
                    return True
                if key == Qt.Key.Key_Escape:
                    if self.search.text():
                        self.search.clear()
                    elif listed:
                        self.focus_list()
                    return True
        return super().eventFilter(obj, ev)

    @staticmethod
    def _dropped_folders(event):
        md = event.mimeData()
        if not md.hasUrls():
            return []
        return [u.toLocalFile() for u in md.urls()
                if u.isLocalFile() and os.path.isdir(u.toLocalFile())]

    def dragEnterEvent(self, event):
        # Folders are registered here; files fall through to the main window,
        # which opens them in the viewer.
        if self._dropped_folders(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        folders = self._dropped_folders(event)
        if folders:
            event.acceptProposedAction()
            self.add_folders(folders)
        else:
            event.ignore()
