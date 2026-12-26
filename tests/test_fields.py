"""Tests for the fields of research and teaching collections."""

import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
import pydicom
from datetime import date, timedelta
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import (
        QAbstractButton, QApplication, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
        QPlainTextEdit, QScrollArea,
    )
    import hv_library_ui as ui
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
import hv_collection as hvc                         # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_study                  # noqa: E402


class MergeTests(unittest.TestCase):
    def test_the_side_that_changed_something_wins(self):
        base = {'title': 'a', 'group': 'x', 'level': 'primary'}
        self.assertEqual(hvc.merge_fields(base, base, {**base, 'title': 'b'}), {**base, 'title': 'b'})
        self.assertEqual(hvc.merge_fields(base, {**base, 'group': 'y'}, {**base, 'title': 'b'}),
                         {'title': 'b', 'group': 'y', 'level': 'primary'})
        self.assertEqual(hvc.merge_fields(base, base, {'title': 'a'}), {'title': 'a'})     # emptied there
        self.assertEqual(hvc.merge_fields(base, {}, base), {})                             # emptied here

    def test_nothing_typed_is_lost_when_both_changed(self):
        base = {'findings': 'old', 'title': 'old', 'decision': 'include'}
        got = hvc.merge_fields(base, {'findings': 'mine', 'title': 'one', 'decision': 'exclude'},
                               {'findings': 'theirs', 'title': 'two'})
        self.assertEqual(got, {'findings': 'mine\ntheirs', 'title': 'one / two', 'decision': 'exclude'})
        self.assertEqual(hvc.merge_fields(None, {'title': 'HCC'}, {'title': 'HCC, S8'}), {'title': 'HCC, S8'})
        self.assertEqual(hvc.merge_fields(base, {'title': 'new'}, {}), {'title': 'new'})

    def test_entries_edited_by_hand(self):
        self.assertIsNone(hvc.fields_of({}))
        self.assertIsNone(hvc.fields_of({'fields': ['x']}))
        entry = {'fields': {'title': 'a', 'level': 3, 'mine': {'k': 1}, 'group': ''}}
        self.assertEqual(hvc.fields_of(entry), {'title': 'a'})
        hvc.fields_to_entry(entry, {'group': 'g', 'title': 'b'})
        self.assertEqual(entry['fields'], {'title': 'b', 'group': 'g', 'level': 3, 'mine': {'k': 1}})
        self.assertEqual(list(entry['fields'])[:2], ['group', 'title'])          # always in one order


class LibraryFieldsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvf-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data, self.home = os.path.join(self.tmp, 'reading'), os.path.join(self.tmp, 'home')
        self.kim, _ = write_study(os.path.join(self.data, 'kim'), series=[(2, 'T2', 2)],
                                  patient_name='김영희', patient_id='P1')
        self.lee, _ = write_study(os.path.join(self.data, 'lee'), series=[(2, 'Lung', 2)],
                                  patient_name='이철수', patient_id='P2')
        self.lib = self.open('here')
        self.src = self.lib.add_root(self.data)[0]
        self.lib.scan_root(self.src)
        self.rid = self.lib.create_collection('Liver', self.home, purpose='teaching')
        self.path = self.lib.root_path(self.rid)
        self.fill(self.lib, self.rid)

    def open(self, name):
        lib = Library(os.path.join(self.tmp, name, 'library.db'))
        self.addCleanup(lib.close)
        return lib

    def fill(self, lib, rid):
        lib.copy_into(rid, [lib.copy_plan(rid, uid, self.src) for uid in (self.kim, self.lee)])
        lib.scan_root(rid)

    def fields(self, lib, rid, uid):
        return next(s for s in lib.studies() if s['study_uid'] == uid)['fields'].get(rid, {})

    def manifest(self):
        with open(os.path.join(self.path, 'collection.json'), encoding='utf-8') as f:
            return json.load(f)

    def elsewhere(self):
        """The same collection in the library of another PC."""
        lib = self.open('there')
        rid, outcome, _ = lib.adopt_collection(self.path)
        self.assertEqual(outcome, 'added')
        self.assertEqual(lib.roots()[0]['purpose'], self.manifest().get('purpose', 'general'))
        lib.scan_root(rid)
        return lib, rid

    def test_fields_travel_with_the_collection(self):
        self.lib.set_fields(self.rid, [self.kim], {'title': '간 종괴', 'level': 'advanced', 'history': ''})
        self.assertTrue(self.lib.sync_collection(self.rid))
        man = self.manifest()
        self.assertEqual(man['purpose'], 'teaching')
        self.assertEqual(man['studies'][self.kim]['fields'], {'title': '간 종괴', 'level': 'advanced'})
        self.assertNotIn('fields', man['studies'][self.lee])                     # nothing was entered
        lib, rid = self.elsewhere()
        self.assertEqual(lib.roots()[0]['purpose'], 'teaching')
        self.assertEqual(self.fields(lib, rid, self.kim), {'title': '간 종괴', 'level': 'advanced'})

    def test_edits_on_two_pcs_come_together(self):
        self.lib.set_fields(self.rid, [self.kim], {'title': 'A', 'diagnosis': 'HCC', 'level': 'primary'})
        self.lib.sync_collection(self.rid)
        lib, rid = self.elsewhere()
        lib.set_fields(rid, [self.kim], {'findings': 'washout', 'diagnosis': 'ICC', 'level': ''})
        lib.set_purpose(rid, 'research')
        self.assertTrue(lib.sync_collection(rid))
        self.lib.set_fields(self.rid, [self.kim], {'title': 'B', 'diagnosis': 'cHCC-CCA'})
        self.assertTrue(self.lib.sync_collection(self.rid))
        both = {'title': 'B', 'findings': 'washout', 'diagnosis': 'cHCC-CCA / ICC'}
        self.assertEqual(self.fields(self.lib, self.rid, self.kim), both)
        self.assertEqual(self.lib.roots()[0]['purpose'], 'research')
        lib.sync_collection(rid)
        self.assertEqual(self.fields(lib, rid, self.kim), both)
        before = self.manifest()
        for x, r in ((self.lib, self.rid), (lib, rid)):                          # and it settles
            x.sync_collection(r)
        self.assertEqual(self.manifest(), before)

    def test_a_collection_from_before_there_were_fields(self):
        man = self.manifest()
        del man['purpose']
        hvc.save_manifest(self.path, man)
        lib, rid = self.elsewhere()
        self.assertEqual(lib.roots()[0]['purpose'], 'general')
        self.assertNotIn('purpose', self.manifest())
        lib.set_purpose(rid, 'research')
        lib.sync_collection(rid)
        self.assertEqual(self.manifest()['purpose'], 'research')

    def test_a_library_from_before_there_were_fields(self):
        self.lib.close()
        db = sqlite3.connect(self.lib.db_path)
        db.execute("DROP TABLE study_fields")
        db.execute("ALTER TABLE root RENAME TO r")
        db.execute("CREATE TABLE root(id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'folder', "
                   "path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, ctype TEXT, added_at REAL, "
                   "last_scan REAL, n_files INTEGER NOT NULL DEFAULT 0, rel TEXT)")
        db.execute("INSERT INTO root SELECT id, kind, path, name, ctype, added_at, last_scan, "
                   "n_files, rel FROM r")
        db.execute("DROP TABLE r")
        db.commit()
        db.close()
        lib = self.open('here')
        self.assertEqual([(r['purpose'], r['n_studies']) for r in lib.roots()], [('general', 2)] * 2)
        lib.set_fields(self.rid, [self.kim], {'group': 'x'})
        self.assertEqual(self.fields(lib, self.rid, self.kim), {'group': 'x'})

    def test_fields_belong_to_one_collection(self):
        other = self.lib.create_collection('Trial', self.home, purpose='research')
        self.fill(self.lib, other)
        self.lib.set_fields(self.rid, [self.kim], {'title': 'A'})
        self.lib.set_fields(other, [self.kim, self.lee], {'group': 'g'})
        row = next(s for s in self.lib.studies() if s['study_uid'] == self.kim)
        self.assertEqual(row['fields'], {self.rid: {'title': 'A'}, other: {'group': 'g'}})

    def test_kept_by_a_rebuild_and_by_taking_out_and_back_in(self):
        self.lib.set_fields(self.rid, [self.kim], {'title': 'A'})
        self.lib.clear_index()
        for rid in (self.src, self.rid):
            self.lib.scan_root(rid)
        self.assertEqual(self.fields(self.lib, self.rid, self.kim), {'title': 'A'})
        for path in self.lib.trash_list(self.rid, self.kim):
            shutil.rmtree(path)
        self.lib.forget_copy(self.rid, self.kim)
        self.assertNotIn(self.kim, self.manifest()['studies'])
        self.fill(self.lib, self.rid)
        self.assertEqual(self.manifest()['studies'][self.kim]['fields'], {'title': 'A'})

    def test_gone_with_the_collection(self):
        self.lib.set_fields(self.rid, [self.kim], {'title': 'A'})
        self.lib.remove_root(self.rid)
        again = self.lib.create_collection('Other', self.home)
        self.assertEqual(again, self.rid)                                        # the id is used again
        self.fill(self.lib, again)
        self.assertEqual(self.fields(self.lib, again, self.kim), {})
        self.lib.set_fields(again, [self.kim], {'title': 'A'})
        self.lib.wipe()
        self.assertEqual(self.lib._conn().execute("SELECT COUNT(*) FROM study_fields").fetchone(), (0,))

    def test_what_could_not_be_written(self):
        self.lib.set_fields(self.rid, [self.kim, self.lee], {'title': 'A'})
        self.assertEqual(self.lib.unwritten_fields(self.rid), 2)
        self.lib.sync_collection(self.rid)
        self.assertEqual(self.lib.unwritten_fields(self.rid), 0)
        os.rename(self.path, self.path + '-unplugged')
        self.lib.set_fields(self.rid, [self.lee], {'title': ''})
        self.assertFalse(self.lib.sync_collection(self.rid))
        self.assertEqual(self.lib.unwritten_fields(self.rid), 1)

    def test_import(self):
        self.lib.set_fields(self.rid, [self.kim], {'title': 'A', 'diagnosis': 'HCC'})
        self.lib.set_fields(self.rid, [self.lee], {'title': 'L'})
        file = self.lib.export_to(os.path.join(self.tmp, 'usb', 'x.db'))
        new = self.open('new')                                   # nothing there: all of it, under other ids
        new.add_root(os.path.join(self.tmp, 'usb'))
        self.assertEqual(new.import_from(file)['entries'], 2)
        rid = next(r['id'] for r in new.roots() if r['purpose'] == 'teaching')
        self.assertNotEqual(rid, self.rid)
        self.assertEqual(self.fields(new, rid, self.kim), {'title': 'A', 'diagnosis': 'HCC'})
        new.set_fields(rid, [self.kim], {'title': 'B', 'diagnosis': ''})
        new.set_purpose(rid, 'research')
        self.assertEqual(new.import_from(file)['entries'], 1)    # there already: only what is empty
        self.assertEqual(self.fields(new, rid, self.kim), {'title': 'B', 'diagnosis': 'HCC'})
        self.assertEqual(next(r['purpose'] for r in new.roots() if r['id'] == rid), 'research')


class CarriedTests(unittest.TestCase):
    """What was entered in a collection goes along into de-identified copies."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvfc-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data, self.home = os.path.join(self.tmp, 'reading'), os.path.join(self.tmp, 'home')
        self.kim, self.lee = (write_study(
            os.path.join(self.data, d), series=[(2, 'T2', 2)], patient_name=name, patient_id=pid,
            birth_date=birth, study_date='20261224', institution='가나대학교병원')[0]
            for d, name, pid, birth in (('kim', 'KIM^YOUNGHEE=金英姬=김영희', '10234567', '19700315'),
                                        ('lee', 'LEE^CHULSOO=李哲洙=이철수', '20345678', '19611102')))
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.addCleanup(self.lib.close)
        self.folder = self.lib.add_root(self.data)[0]
        self.lib.scan_root(self.folder)
        self.src = self.collection('teaching')

    def collection(self, purpose):
        rid = self.lib.create_collection(purpose, self.home, purpose=purpose)
        self.lib.copy_into(rid, [self.lib.copy_plan(rid, u, self.folder) for u in (self.kim, self.lee)])
        self.lib.scan_root(rid)
        return rid

    def anonymous(self, purpose='teaching', name='copies'):
        return self.lib.create_anonymous(name, self.home, 'HCC', purpose=purpose)

    def add(self, rid, *uids, fields_from=None, **kw):
        src = self.src if fields_from is None else fields_from
        res = self.lib.copy_into(rid, [self.lib.copy_plan(rid, u, src, src) for u in uids], **kw)
        self.lib.scan_root(rid)
        self.lib.sync_collection(rid)
        return res

    def copies(self, rid):
        """{number: fields} as the list shows them."""
        return {s['patient_id']: s['fields'].get(rid, {}) for s in self.lib.studies()
                if any(r == rid for r, _n in s['locations'])}

    def written(self, rid):
        with open(os.path.join(self.lib.root_path(rid), 'collection.json'), encoding='utf-8') as f:
            return f.read()

    def test_what_was_entered_goes_along(self):
        fields = {'title': '간 S8의 2.4 cm 종괴', 'history': '58세 남자, 만성 B형간염. AFP 12 ng/mL',
                  'findings': 'b=0, 50, 400, 800 s/mm2\n동맥기 과조영, 문맥기 washout',
                  'level': 'advanced', 'category': 'abdomen'}
        self.lib.set_fields(self.src, [self.kim], fields)
        self.lib.set_comment(self.kim, '김영희 님')
        self.lib.set_tags(self.kim, '김영희')
        rid = self.anonymous()
        res = self.add(rid, self.kim, self.lee)
        self.assertEqual((res['new'], res['carried'], res['held_back']), (4, 1, []))
        self.assertEqual(self.copies(rid), {'HCC-001': fields, 'HCC-002': {}})
        text = self.written(rid)
        self.assertIn('만성 B형간염', text)
        self.assertNotIn('김영희', text)                          # tags and memo stay behind
        self.assertEqual(json.loads(text)['purpose'], 'teaching')

    def test_fields_that_tell_who_it_is_stay_behind(self):
        self.lib.set_fields(self.src, [self.kim], {
            'title': '김영희 간 종괴', 'history': '가나대학교병원에서 의뢰', 'findings': '2.4 cm 종괴',
            'diagnosis': 'HCC (10234567)', 'differential': '2025-03-15 CT에는 없음',
            'discussion': 'Kim, 12/24', 'level': 'primary'})
        self.lib.set_fields(self.src, [self.lee], {'title': '김영희 님과 비슷한 증례'})
        rid = self.anonymous()
        res = self.add(rid, self.kim, self.lee)
        self.assertEqual(res['carried'], 2)
        self.assertEqual([(p['code'], f, words) for p, f, words in res['held_back']], [
            ('HCC-001', 'title', ['김영희']), ('HCC-001', 'history', ['가나대학교병원']),
            ('HCC-001', 'diagnosis', ['10234567']), ('HCC-001', 'differential', ['2025-03-15']),
            ('HCC-001', 'discussion', ['Kim', '12/24'])])
        self.assertEqual(self.copies(rid)['HCC-001'], {'findings': '2.4 cm 종괴', 'level': 'primary'})
        for word in ('10234567', '2025-03-15', '가나대학교병원', '12/24'):
            self.assertNotIn(word, self.written(rid))
        # the original collection keeps everything
        kept = next(s for s in self.lib.studies() if s['study_uid'] == self.kim)['fields'][self.src]
        self.assertEqual(kept['diagnosis'], 'HCC (10234567)')

    def test_every_series_is_asked_for_names(self):
        two = write_study(os.path.join(self.data, 'two'), series=[(1, 'T2', 1), (2, 'DWI', 1)],
                          patient_name='CHOI', patient_id='00040567')[0]
        path = os.path.join(self.data, 'two', 'S002', 'IM0001.dcm')
        ds = pydicom.dcmread(path)
        ds.OperatorsName = '방사선^사'
        ds.save_as(path)
        self.lib.scan_root(self.folder)
        self.lib.copy_into(self.src, [self.lib.copy_plan(self.src, two, self.folder)])
        self.lib.scan_root(self.src)
        self.lib.set_fields(self.src, [two], {'title': '방사선사 촬영', 'history': 'ID 40567', 'findings': 'x'})
        rid = self.anonymous()
        self.assertEqual([(f, w) for _p, f, w in self.add(rid, two)['held_back']],
                         [('title', ['방사선사']), ('history', ['40567'])])

    def test_told_once(self):
        self.lib.set_fields(self.src, [self.kim], {'title': '김영희'})
        rid = self.anonymous()
        res = self.add(rid, self.kim)
        self.assertEqual((res['carried'], len(res['held_back'])), (0, 1))
        self.assertNotIn('김영희', self.written(rid))
        res = self.add(rid, self.kim)
        self.assertEqual((res['carried'], res['held_back']), (0, []))

    def test_only_what_the_copies_are_for(self):
        research = self.collection('research')
        self.lib.set_fields(research, [self.kim], {
            'subject': 'S-01', 'group': '치료군', 'timepoint': 'baseline', 'decision': 'exclude',
            'reason': '움직임', 'title': 'of the time it was for teaching'})
        self.lib.set_fields(research, [self.lee], {'decision': 'include', 'reason': 'hidden by now'})
        self.assertEqual(self.lib.purposes_entered(research, [self.kim]), {'research', 'teaching'})
        self.assertEqual(self.lib.purposes_entered(research, [self.lee]), {'research'})
        self.assertEqual(self.lib.purposes_entered(self.src, [self.lee]), set())
        self.assertEqual(self.lib.purposes_entered(None, [self.lee]), set())
        rid = self.anonymous('research')
        self.assertEqual(self.add(rid, self.kim, self.lee, fields_from=research)['carried'], 2)
        self.assertEqual(self.copies(rid), {
            'HCC-001': {'group': '치료군', 'timepoint': 'baseline', 'decision': 'exclude', 'reason': '움직임'},
            'HCC-002': {'decision': 'include'}})
        plain = self.anonymous('general', 'plain')
        self.assertEqual(self.add(plain, self.kim, fields_from=research)['carried'], 0)
        self.assertNotIn('fields', self.written(plain))
        self.lib.set_fields(self.src, [self.lee], {'subject': 'S-02'})
        self.assertEqual(self.lib.purposes_entered(self.src, [self.lee]), set())

    def test_what_was_taken_out_of_a_copy_does_not_come_back(self):
        self.lib.set_fields(self.src, [self.kim, self.lee], {'title': 'one', 'history': 'two'})
        rid = self.anonymous()
        self.add(rid, self.kim, self.lee)
        kim, lee = (next(s['study_uid'] for s in self.lib.studies() if s['patient_id'] == code
                         and any(r == rid for r, _n in s['locations'])) for code in ('HCC-001', 'HCC-002'))
        self.lib.set_fields(rid, [kim], {'title': '', 'history': ''})
        self.lib.set_fields(rid, [lee], {'title': 'mine'})
        self.assertEqual(self.add(rid, self.kim, self.lee)['carried'], 0)
        self.assertEqual(self.copies(rid), {'HCC-001': {}, 'HCC-002': {'title': 'mine', 'history': 'two'}})

    def test_nor_before_it_reached_the_folder(self):
        self.lib.set_fields(self.src, [self.kim], {'title': 'one'})
        rid = self.anonymous()
        plan = self.lib.copy_plan(rid, self.kim, self.src, self.src)
        self.assertEqual(self.lib.copy_into(rid, [plan])['carried'], 1)
        self.lib.set_fields(rid, [plan['study_uid']], {'title': ''})
        self.assertNotIn('fields', self.written(rid))
        plan = self.lib.copy_plan(rid, self.kim, self.src, self.src)
        self.assertEqual(self.lib.copy_into(rid, [plan])['carried'], 0)
        self.lib.scan_root(rid)
        self.assertEqual(self.copies(rid), {'HCC-001': {}})

    def test_what_another_pc_entered_is_not_written_over(self):
        self.lib.set_fields(self.src, [self.kim], {'title': 'mine'})
        rid = self.anonymous()
        plan = self.lib.copy_plan(rid, self.kim, self.src)              # without the fields
        self.assertEqual(self.lib.copy_into(rid, [plan])['carried'], 0)
        self.lib.scan_root(rid)
        self.lib.sync_collection(rid)
        man = json.loads(self.written(rid))
        man['studies'][plan['study_uid']]['fields'] = {'title': 'theirs'}
        hvc.save_manifest(self.lib.root_path(rid), man)
        self.assertEqual(self.add(rid, self.kim)['carried'], 0)
        self.assertEqual(self.copies(rid), {'HCC-001': {'title': 'theirs'}})

    def test_copies_from_before_get_the_fields_when_added_again(self):
        rid = self.anonymous()
        self.add(rid, self.kim)
        self.lib.set_fields(self.src, [self.kim], {'title': 'late', 'history': 'MRN 10234567'})
        res = self.add(rid, self.kim)
        self.assertEqual((res['new'], res['old'], res['carried']), (0, 2, 1))
        self.assertEqual([(p['code'], f) for p, f, _w in res['held_back']], [('HCC-001', 'history')])
        self.assertEqual(self.copies(rid), {'HCC-001': {'title': 'late'}})

    def test_nothing_is_carried_unchecked(self):
        rid = self.anonymous()
        self.add(rid, self.kim)
        self.lib.set_fields(self.src, [self.kim], {'title': 'harmless', 'level': 'primary'})
        for folder, _dirs, names in os.walk(self.lib.root_path(self.src)):
            for name in names:
                if name.endswith('.dcm'):
                    os.remove(os.path.join(folder, name))
        res = self.add(rid, self.kim)
        self.assertEqual([(f, words) for _p, f, words in res['held_back']], [('title', [])])
        self.assertEqual(self.copies(rid), {'HCC-001': {'level': 'primary'}})

    def test_studies_that_did_not_go_in_leave_nothing(self):
        us = write_study(os.path.join(self.data, 'us'), series=[(3, 'US', 1)], modality='US',
                         patient_name='PARK', patient_id='30456789')[0]
        self.lib.scan_root(self.folder)
        self.lib.copy_into(self.src, [self.lib.copy_plan(self.src, us, self.folder)])
        self.lib.scan_root(self.src)
        self.lib.set_fields(self.src, [us, self.kim], {'title': 'PARK 30456789'})
        rid = self.anonymous()
        res = self.add(rid, us)
        self.assertEqual((res['new'], res['carried'], res['held_back']), (0, 0, []))
        res = self.add(rid, self.kim, is_cancelled=lambda: True)
        self.assertEqual((res['cancelled'], res['carried'], res['held_back']), (True, 0, []))
        self.assertNotIn('PARK', self.written(rid))
        with contextlib.closing(sqlite3.connect(self.lib.db_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM study_fields WHERE root_id=?",
                                        (rid,)).fetchone()[0], 0)


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class FieldsPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvfui-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data, self.home = os.path.join(self.tmp, 'reading'), os.path.join(self.tmp, 'home')
        self.uids = []
        for n, name in enumerate(('Ahn', 'Baek', 'Cho')):
            day = (date.today() - timedelta(days=n)).strftime('%Y%m%d')
            self.uids.append(write_study(os.path.join(self.data, name), series=[(2, 'T2', 2)],
                                         patient_name=name, patient_id=f'P{n}', study_date=day)[0])
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        strings = ui.STRINGS['en']
        self.page = ui.LibraryPage(self.lib, lambda k: strings.get(k, k), os.path.join(self.tmp, 'thumbs'))
        self.page._warn = lambda _t: None
        self.page._trash = lambda _p: False                      # never the real recycle bin
        self.page.resize(1400, 900)
        self.page.show()
        self.addCleanup(self._close)
        self.page.add_folders([self.data])
        self.wait()
        self.form = self.page.fields

    def _close(self):
        self.page.shutdown()
        self.page.close()
        self.page.deleteLater()
        self.pump(0.05)
        self.lib.close()

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def wait(self):
        self.pump(0.05)
        end = time.time() + 20
        while (self.page.scanner.busy() or self.page.copier.busy()) and time.time() < end:
            self.pump(0.02)
        self.pump(0.15)

    def make(self, purpose, anon=None, name=None):
        rid, problem = self.page.new_collection(name or purpose, self.home, anon, purpose)
        self.assertEqual(problem, '')
        self.page.add_to_collection(self.uids, rid)
        self.wait()
        self.show(rid)
        return rid

    def show(self, rid):
        view = ('root', rid) if rid is not None else ('quick', 'all')
        for i in range(self.page.tree.topLevelItemCount()):
            top = self.page.tree.topLevelItem(i)
            for k in range(top.childCount()):
                if top.child(k).data(0, Qt.ItemDataRole.UserRole) == view:
                    self.page.tree.setCurrentItem(top.child(k))
        self.pump(0.12)
        self.assertEqual(self.page._view, view)

    def select(self, *uids):
        self.page.table.clearSelection()
        sm = self.page.table.selectionModel()
        for uid in uids:
            i = self.page.proxy.mapFromSource(self.page.model.index(self.page.model.row_of(uid), 0))
            sm.select(i, sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
            sm.setCurrentIndex(i, sm.SelectionFlag.NoUpdate)
        self.pump(0.12)

    def stored(self, rid, uid):
        return next(s for s in self.lib.studies() if s['study_uid'] == uid)['fields'].get(rid, {})

    def chip(self, field, word):
        QTest.mouseClick(self.form._chips[field][word], Qt.MouseButton.LeftButton)

    def columns(self):
        hh = self.page.table.horizontalHeader()
        order = sorted(range(hh.count()), key=hh.visualIndex)
        return [self.page.model.headerData(c, Qt.Orientation.Horizontal) for c in order
                if not hh.isSectionHidden(c)]

    def test_shown_for_what_the_list_shows(self):
        plain = ['', 'Patient', 'ID', 'Sex/Age', 'Date', 'Mod', 'Description', 'Series / Images',
                 'Memo', 'Location']
        before = self.columns()
        self.assertEqual(len(before), len(plain))
        self.assertFalse(self.page.right.isVisible())
        self.make('research')
        self.assertTrue(self.page.right.isVisible() and self.page.detail.parent() is self.page.right)
        self.assertEqual(self.columns()[1:6], [before[1], 'Subject no.', 'Group', 'Timepoint', 'Inclusion'])
        self.assertTrue(self.form.editors['subject'].isVisible())
        self.assertFalse(self.form.editors['title'].isVisible() or self.form.hint.isVisible())
        self.make('teaching')
        self.assertEqual(self.columns()[1:6], [before[1], 'Title', 'Diagnosis', 'Level', 'Category'])
        self.assertFalse(self.form.editors['subject'].isVisible())
        self.make('general')
        self.assertFalse(self.page.right.isVisible())
        self.assertTrue(self.page.detail.isVisible() and self.page.d_loc.isVisible())
        self.assertEqual(self.columns(), before)
        self.show(None)
        self.assertEqual(self.columns(), before)

    def test_the_window_does_not_grow(self):
        """Made as narrow as it goes, it keeps its width whatever is shown."""
        views = [self.make(p) for p in ('teaching', 'research', 'general')]
        views.append(self.make('teaching', ('X', 'shift'), 'copies'))
        page, scroll = self.page, self.form.findChild(QScrollArea)
        win = QMainWindow()
        win.setCentralWidget(page)
        win.show()
        self.addCleanup(win.close)
        self.addCleanup(page.setParent, None)
        # The fields need more than the details above them, or (Korean) less.
        for lang in ('en', 'ko'):
            page._tr = self.form._tr = lambda k, words=ui.STRINGS[lang]: words.get(k, k)
            page.retranslate()
            self.show(None)
            self.assertLess(page.stack.minimumSizeHint().width(),              # the welcome text wraps
                            page.empty_body.fontMetrics().horizontalAdvance(page.empty_body.text()) // 2)
            win.resize(100, 700)
            self.pump(0.1)
            least = win.width()
            for rid in [*views, None, *views[::-1], 'hide', *views, None, 'answer', 'show', *views]:
                if isinstance(rid, str):
                    if rid == 'answer':
                        self.show(views[0])
                        self.select(self.uids[0])
                        page._show_answer()
                    else:
                        page.hide_diagnoses(rid == 'hide')
                    self.pump(0.1)
                else:
                    self.show(rid)
                self.assertEqual(win.width(), least)
                self.assertLessEqual(page.layout().totalMinimumSize().width(), page.width())  # no overlap
                if page.right.isVisible():
                    self.assertLessEqual(scroll.widget().minimumSizeHint().width(), scroll.viewport().width())
                    self.assertEqual(page.detail.width(), page.right.width())
                    self.assertEqual(page.right.width(), max(self.form.needed_width(),
                                                             page.detail.minimumSizeHint().width()))
                self.assertGreaterEqual(page.detail.width(), page.detail.minimumSizeHint().width())
        # with room for them the columns are as wide as they were made to be
        win.resize(least + 700, 700)
        self.show(views[0])
        self.assertEqual(page._side.width(), 270)
        self.assertEqual(page.right.width(), max(400, self.form.needed_width()))
        self.show(None)
        self.assertEqual((page._side.width(), page.detail.width()),
                         (270, max(370, page.detail.minimumSizeHint().width())))

    def test_typing_is_saved_for_the_study_it_was_typed_for(self):
        rid, other = self.make('teaching'), self.make('teaching', name='other')
        self.show(rid)
        self.select(self.uids[0])
        QTest.keyClicks(self.form.editors['title'], 'Liver mass ')
        self.form.editors['findings'].setPlainText('washout\ncapsule')
        self.pump(0.9)                                           # by itself, after a moment
        self.assertEqual(self.stored(rid, self.uids[0]), {'title': 'Liver mass', 'findings': 'washout\ncapsule'})
        QTest.keyClicks(self.form.editors['title'], 'S8')
        self.select(self.uids[1])                                # at once, when it is left
        self.assertEqual(self.stored(rid, self.uids[0])['title'], 'Liver mass S8')
        self.assertEqual(self.stored(rid, self.uids[1]), {})
        self.assertEqual(self.form.editors['title'].text(), '')
        QTest.keyClicks(self.form.editors['title'], 'Second')
        self.show(other)                                         # for another collection, too
        self.assertEqual(self.stored(rid, self.uids[1]), {'title': 'Second'})
        self.assertEqual(self.stored(other, self.uids[1]), {})
        self.show(rid)
        self.select(self.uids[2])
        QTest.keyClicks(self.form.editors['diagnosis'], 'FNH')
        self.page.shutdown()                                     # and when the program is closed
        with open(os.path.join(self.lib.root_path(rid), 'collection.json'), encoding='utf-8') as f:
            studies = json.load(f)['studies']
        self.assertEqual(studies[self.uids[2]]['fields'], {'diagnosis': 'FNH'})
        self.assertEqual(studies[self.uids[0]]['fields']['title'], 'Liver mass S8')

    def test_tried_again_when_storing_failed(self):
        rid = self.make('teaching')
        self.select(self.uids[0])
        self.form.editors['title'].setText('A')
        with mock.patch.object(self.lib, 'set_fields', side_effect=sqlite3.OperationalError('disk is full')):
            self.assertRaises(sqlite3.OperationalError, self.page._save_fields)
        self.select(self.uids[1])
        self.assertEqual(self.stored(rid, self.uids[0]), {'title': 'A'})
        self.assertEqual(self.stored(rid, self.uids[1]), {})

    def test_a_refresh_leaves_what_is_being_typed(self):
        rid = self.make('teaching')
        self.select(self.uids[0])
        self.page.activateWindow()
        title = self.form.editors['title']
        title.setFocus()
        self.pump(0.05)
        QTest.keyClicks(title, 'Liver ')
        self.pump(0.9)                                           # stored without the space
        self.lib.set_fields(rid, [self.uids[0]], {'history': 'from elsewhere'})
        for _ in range(2):
            self.page.reload()                                   # a scan that is going on does this
            self.pump(0.12)
        self.assertEqual(title.text(), 'Liver ')
        self.assertEqual(self.form.editors['history'].toPlainText(), 'from elsewhere')
        QTest.keyClicks(title, 'mass')
        self.page._flush_edits()
        self.assertEqual(self.stored(rid, self.uids[0]), {'title': 'Liver mass', 'history': 'from elsewhere'})

    def test_several_studies_at_once(self):
        rid = self.make('research')
        a, b, c = self.uids
        self.select(a)
        self.form.editors['group'].setText('control')
        self.form.editors['subject'].setText('S-1')
        self.select(a, b)
        self.assertFalse(self.form.editors['subject'].isEnabled())        # is not the same for two
        self.assertEqual((self.form.editors['group'].text(), self.form.editors['group'].placeholderText()),
                         ('', '(different)'))
        self.form.editors['timepoint'].setText('baseline')
        self.chip('decision', 'exclude')
        self.assertEqual(self.stored(rid, a), {'group': 'control', 'subject': 'S-1',
                                               'timepoint': 'baseline', 'decision': 'exclude'})
        self.assertEqual(self.stored(rid, b), {'timepoint': 'baseline', 'decision': 'exclude'})
        self.assertEqual(self.stored(rid, c), {})
        self.form.editors['reason'].setText('motion')
        self.select(b)
        self.assertEqual(self.form.editors['reason'].text(), 'motion')
        self.assertEqual(self.stored(rid, a)['reason'], 'motion')
        arrow, words = self.form._used['group']                  # offered again
        self.assertEqual((arrow.isVisible(), words), (True, ['control']))
        with mock.patch.object(QMenu, 'exec', lambda menu, _pos: menu.actions()[0]):
            arrow.trigger()
        self.page._save_fields()
        self.assertEqual(self.stored(rid, b)['group'], 'control')

    def test_choices(self):
        rid = self.make('research')
        self.select(self.uids[0])
        self.assertFalse(self.form.editors['reason'].isVisible())
        self.chip('decision', 'exclude')
        self.assertTrue(self.form.editors['reason'].isVisible())
        self.form.editors['reason'].setText('motion')
        self.chip('decision', 'include')
        self.assertFalse(self.form.editors['reason'].isVisible())
        self.assertEqual(self.stored(rid, self.uids[0])['decision'], 'include')
        self.chip('decision', 'include')                         # a second click takes it back
        self.assertNotIn('decision', self.stored(rid, self.uids[0]))
        rid = self.make('teaching')
        self.select(self.uids[0])
        combo = self.form.editors['category']
        combo.setCurrentIndex(combo.findData('breast'))
        combo.activated.emit(combo.currentIndex())
        self.assertEqual(self.stored(rid, self.uids[0]), {'category': 'breast'})
        combo.setFocus()
        self.app.sendEvent(combo, QWheelEvent(
            QPointF(5, 5), combo.mapToGlobal(QPointF(5, 5)), QPoint(), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertEqual(combo.currentData(), 'breast')
        self.select(self.uids[1])
        self.assertEqual(combo.currentData(), '')
        self.assertFalse(any(b.isChecked() for b in self.form._chips['level'].values()))

    def test_search_and_sorting(self):
        rid = self.make('teaching')
        for uid, level, title in zip(self.uids, ('advanced', 'primary', 'intermediate'),
                                     ('Case 10', 'Case 2', 'Case 1')):
            self.lib.set_fields(rid, [uid], {'level': level, 'title': title, 'findings': f'{title} ring'})
        self.page.reload()

        def shown():
            return [self.page._row_at(self.page.proxy.index(i, 0))['patient_name']
                    for i in range(self.page.proxy.rowCount())]
        col = {f: c for c, f in ui._COL_FIELDS.items()}
        self.page.table.sortByColumn(col['level'], Qt.SortOrder.AscendingOrder)
        self.assertEqual(shown(), ['Baek', 'Cho', 'Ahn'])        # basic, intermediate, advanced
        self.page.table.sortByColumn(col['title'], Qt.SortOrder.AscendingOrder)
        self.assertEqual(shown(), ['Cho', 'Baek', 'Ahn'])        # 1, 2, 10
        self.page.search.setText('ring basic')                   # words as they are shown
        self.assertEqual(shown(), ['Baek'])
        self.page.search.setText('')
        self.show(None)                                          # the column is gone: by date again
        self.assertEqual(shown(), ['Ahn', 'Baek', 'Cho'])
        self.assertEqual(self.page.table.horizontalHeader().sortIndicatorSection(), ui.C_DATE)

    def test_changing_the_purpose_keeps_what_was_entered(self):
        rid = self.make('research')
        self.select(self.uids[0])
        self.form.editors['group'].setText('A')

        def choose(menu, _pos):
            sub = next(a.menu() for a in menu.actions() if a.text() == 'Purpose')
            self.assertEqual([a.isChecked() for a in sub.actions()], [False, True, False])
            return sub.actions()[2]
        item = self.page.tree.currentItem()
        with mock.patch.object(QMenu, 'exec', choose):
            self.page._source_menu(self.page.tree.visualItemRect(item).center())
        self.pump(0.12)
        self.assertTrue(self.form.editors['title'].isVisible())
        self.assertFalse(self.form.editors['group'].isVisible())
        self.assertEqual(self.stored(rid, self.uids[0]), {'group': 'A'})
        self.page._finish_sync(5)
        self.assertEqual(hvc.load_manifest(self.lib.root_path(rid))[0]['purpose'], 'teaching')
        self.page.set_purpose(rid, 'research')
        self.pump(0.12)
        self.assertEqual(self.form.editors['group'].text(), 'A')
        self.page._finish_sync(5)
        man, _digest = hvc.load_manifest(self.lib.root_path(rid))
        self.assertEqual(man['purpose'], 'research')

    def visible_text(self):
        """All that can be read on the page."""
        page, hh = self.page, self.page.table.horizontalHeader()
        out = [getattr(w, '_full', '') or w.text()                      # also what is cut for want of room
               for kind in (QLabel, QLineEdit, QAbstractButton) for w in page.findChildren(kind)
               if w.isVisible()]
        out += [w.toPlainText() for w in page.findChildren(QPlainTextEdit) if w.isVisible()]
        out += [str(page.proxy.index(r, c).data() or '') for r in range(page.proxy.rowCount())
                for c in range(page.proxy.columnCount()) if not hh.isSectionHidden(c)]
        return '\n'.join(out)

    def test_hiding_diagnoses(self):
        rid, page, form = self.make('teaching'), self.page, self.form
        ahn, baek, _cho = self.uids
        answer = {'title': 'aTitle', 'findings': 'aFindings', 'diagnosis': 'aDiagnosis',
                  'differential': 'aDifferential', 'discussion': 'aDiscussion'}
        shown = {'history': 'aHistory', 'level': 'advanced', 'category': 'chest'}
        self.lib.set_fields(rid, [ahn], {**answer, **shown})
        self.lib.set_comment(ahn, 'aMemo')
        self.lib.set_tags(ahn, 'aTag')
        page.reload()
        self.select(ahn)
        secret = [*answer.values(), 'aMemo', 'aTag', 'Test study']
        seen = lambda: [x for x in secret if x in self.visible_text()]              # noqa: E731
        self.assertEqual(seen(), secret)
        self.assertTrue(form.hide_btn.isVisible() and not form.show_btn.isVisible())
        columns, changed = self.columns(), []
        page.hiding_changed.connect(lambda: changed.append(page.hides_diagnosis(f'study:x@{rid}')))
        page.table.sortByColumn(next(c for c, f in ui._COL_FIELDS.items() if f == 'diagnosis'),
                                Qt.SortOrder.AscendingOrder)
        QTest.mouseClick(form.hide_btn, Qt.MouseButton.LeftButton)
        self.assertEqual((seen(), changed), ([], [True]))           # at once
        self.pump(0.12)
        self.assertEqual(seen(), [])
        self.assertEqual([c for c in columns if c not in self.columns()],
                         ['Title', 'Diagnosis', 'Description', 'Memo'])
        self.assertEqual(page.table.horizontalHeader().sortIndicatorSection(), ui.C_DATE)
        self.assertIn('aHistory', self.visible_text())
        self.assertTrue(form._chips['level']['advanced'].isChecked() and form._chips['level']['advanced'].isVisible())
        # nor does a search give it away
        for text, found in (*((x, 0) for x in secret), ('ahistory', 1), ('chest advanced', 1), ('ahn', 1),
                            ('reading', 0)):
            page.search.setText(text)
            self.assertEqual(page.proxy.rowCount(), found, text)
        page.search.clear()
        self.assertEqual([k for k in (None, '', f'/data/x@{rid}', f'study:x@{rid}1', f'study:x@1{rid}',
                                      f'study:x@{self.lib.roots()[0]["id"]}') if page.hides_diagnosis(k)], [])
        # nor how many studies a saved filter finds, from wherever it is looked at
        for text in ('adiagnosis', 'ahistory'):
            page.search.setText(text)
            page.save_filter(text)
        for view in (rid, None):
            self.show(view)
            counts = {f['name']: page._count(f, date.today()) for f in page._filters}
            self.assertEqual(counts, {'adiagnosis': 0, 'ahistory': 1})
        for text in counts:
            page.delete_filter(text)
        page.search.clear()
        self.show(rid)
        # shown for one study, until another is selected
        self.select(ahn)
        QTest.mouseClick(form.show_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(seen(), secret)
        self.assertNotIn('Diagnosis', self.columns())
        self.assertFalse(form.show_btn.hasFocus())
        page.reload()                                       # a scan, say
        self.pump(0.12)
        self.assertEqual(seen(), secret)
        self.select(baek)
        self.select(ahn)
        self.assertEqual(seen(), [])
        self.select(ahn, baek)
        self.assertFalse(form.show_btn.isEnabled())
        self.assertEqual(seen(), [])
        self.select(ahn)
        page._show_answer()
        self.assertEqual(seen(), secret)
        page._show_answer()
        self.assertEqual(seen(), [])
        page._show_answer()
        self.show(None)
        self.select(ahn)
        self.assertIn('Test study', page.d_sub._full)
        for i in range(page.tree.topLevelItem(2).childCount()):
            page.tree.setCurrentItem(page.tree.topLevelItem(2).child(i))
        self.assertEqual((page._view, seen()), (('root', rid), []))
        self.pump(0.12)
        self.assertEqual(seen(), [])
        # it is about the teaching collections, all of them, and still so the next time
        other = self.make('teaching', name='second')
        self.assertNotIn('Diagnosis', self.columns())
        self.assertTrue(form.show_btn.isVisible())
        self.make('research')
        self.assertFalse(form.hide_btn.isVisible() or form.show_btn.isVisible())
        self.assertTrue(page.memo.isVisible() and 'Description' in self.columns())
        again = ui.LibraryPage(self.lib, page._tr, os.path.join(self.tmp, 'thumbs'))
        self.addCleanup(again.deleteLater)
        self.addCleanup(again.shutdown)
        self.assertTrue(again.hides_diagnosis(f'study:x@{other}'))
        page.set_purpose(other, 'research')
        self.assertFalse(page.hides_diagnosis(f'study:x@{other}'))
        self.show(rid)
        self.select(ahn)
        QTest.mouseClick(form.hide_btn, Qt.MouseButton.LeftButton)
        self.pump(0.12)
        self.assertEqual((seen(), self.columns()), (secret, columns))
        self.assertFalse(page.hides_diagnosis(f'study:x@{rid}'))

    def test_the_keyboard_is_not_left_in_another_field(self):
        """When the field that is typed in gets hidden, the list takes over."""
        rid, page, form = self.make('teaching'), self.page, self.form
        win = page.window()
        for w in (*(form.editors[f] for f in ui._ANSWERS), page.memo, page.tags):
            for hide in (lambda: page.hide_diagnoses(True), page._show_answer):
                self.select(self.uids[0])
                if hide == page._show_answer:
                    page._show_answer()
                w.setFocus()
                self.assertIs(win.focusWidget(), w)
                hide()
                self.assertIs(win.focusWidget(), page.table)
                QTest.keyClick(win.focusWidget(), Qt.Key.Key_Down)
                self.pump(0.12)
                self.assertEqual(page._current_uid(), self.uids[1])
            page.hide_diagnoses(False)
        self.assertEqual([self.stored(rid, u) for u in self.uids], [{}, {}, {}])
        form.editors['history'].setFocus()                          # this one stays
        page.hide_diagnoses(True)
        self.assertIs(win.focusWidget(), form.editors['history'])

    def test_hiding_loses_nothing_that_was_typed(self):
        rid, page, form = self.make('teaching'), self.page, self.form
        ahn, baek, _cho = self.uids
        self.select(ahn)
        form.editors['diagnosis'].setText('HCC')
        page.memo.setPlainText('memo')
        page.tags.setText('tag')
        page.tags.setModified(True)
        page.hide_diagnoses(True)                                  # before any timer fired
        self.pump(0.12)
        page._show_answer()
        form.editors['findings'].setPlainText('washout')
        page.memo.setPlainText('memo 2')
        page._show_answer()                                        # hidden again while pending
        self.select(baek)
        form.editors['history'].setPlainText('fever')
        self.select(ahn)
        rows = {s['study_uid']: s for s in self.lib.studies()}
        self.assertEqual(rows[ahn]['fields'][rid], {'diagnosis': 'HCC', 'findings': 'washout'})
        self.assertEqual((rows[ahn]['comment'], rows[ahn]['tags']), ('memo 2', 'tag'))
        self.assertEqual(rows[baek]['fields'][rid], {'history': 'fever'})
        self.assertEqual((rows[baek]['comment'], rows[baek]['tags']), ('', ''))

    def test_a_memo_not_stored_yet_survives_a_change_of_view(self):
        self.select(self.uids[0])
        self.page.memo.setFocus()
        self.page.memo.setPlainText('just typed')
        self.page.tree.setFocus()
        self.page.reload()
        self.pump(0.12)                                    # sooner than it is stored by itself
        self.assertEqual(self.page.memo.toPlainText(), 'just typed')
        self.page._flush_edits()
        self.assertEqual(self.lib.studies()[0]['comment'] or self.lib.studies()[1]['comment']
                         or self.lib.studies()[2]['comment'], 'just typed')

    def test_deidentified_copies(self):
        self.make('research', ('HCC', 'shift'))
        self.assertEqual(self.columns()[1:5], [self.columns()[1], 'Group', 'Timepoint', 'Inclusion'])
        self.assertNotIn('ID', self.columns())                   # the number is the name
        self.assertFalse(self.form.editors['subject'].isVisible())
        self.assertTrue(self.form.hint.isVisible())              # goes along with the copies

    def test_fields_go_along_into_deidentified_copies(self):
        rid = self.make('teaching')
        a, b, c = self.uids
        self.lib.set_fields(rid, [a], {'title': 'Ahn, liver', 'findings': 'washout'})
        self.lib.set_fields(rid, [b], {'title': 'cyst'})
        self.page.reload()
        self.select(c)
        self.form.editors['title'].setFocus()
        QTest.keyClicks(self.form.editors['title'], 'just typed')               # and not stored yet
        self.page._log, logged = (lambda m: logged.append(m)), []
        said = []
        self.page.message.connect(said.append)
        copies, _problem = self.page.new_collection('copies', self.home, ('HCC', 'shift'), 'teaching')
        self.page.add_to_collection(self.uids, copies)
        self.wait()
        got = {s['patient_id']: s['fields'][copies] for s in self.lib.studies()
               if copies in s['fields']}
        self.assertEqual(got, {'HCC-001': {'findings': 'washout'}, 'HCC-002': {'title': 'cyst'},
                               'HCC-003': {'title': 'just typed'}})
        (dlg,) = self.page.findChildren(ui._LeftOutDialog)
        self.assertEqual(dlg.windowTitle(), 'Text not carried over')
        (table,) = dlg.lists
        self.assertEqual(table.topLevelItemCount(), 1)
        item = table.topLevelItem(0)
        self.assertEqual([item.text(i) for i in (0, 2, 3)], ['HCC-001', 'Title', 'Ahn'])
        self.assertTrue(item.text(1).startswith('Ahn  (P0)'))
        dlg.accept()
        self.assertTrue(any('with what was entered for 3 of the studies' in m for m in said), said)
        (line,) = [m for m in logged if 'copy to' in m]
        self.assertTrue(line.endswith(', fields of 3 studies, 1 fields held back'), line)
        # from a list of everything it is not clear whose fields: none go along,
        # even when the images can only come from there
        self.page.remove_folder(next(r['id'] for r in self.lib.roots() if r['name'] == 'reading'))
        self.show(None)
        other, _problem = self.page.new_collection('other', self.home, ('X', 'shift'), 'teaching')
        self.page.add_to_collection(self.uids, other)
        self.wait()
        self.assertEqual(sum(any(r == other for r, _n in s['locations']) for s in self.lib.studies()), 3)
        self.assertFalse([s for s in self.lib.studies() if other in s['fields']])

    def test_both_kinds_of_things_left_out(self):
        us = write_study(os.path.join(self.data, 'us'), patient_name='Dahl', patient_id='P9', modality='US',
                         series=[(3, 'Liver US', 2)])[0]
        self.page.rescan()
        self.wait()
        self.uids.append(us)
        rid = self.make('teaching')
        self.lib.set_fields(rid, self.uids, {'title': 'Baek and Dahl'})
        warned = []
        self.page._warn = warned.append
        copies, _problem = self.page.new_collection('copies', self.home, ('HCC', 'shift'), 'teaching')
        self.page.add_to_collection([self.uids[1], us], copies)
        self.wait()
        (dlg,) = self.page.findChildren(ui._LeftOutDialog)
        self.assertEqual(dlg.windowTitle(), 'Images left out · Text not carried over')
        self.assertEqual([t.topLevelItemCount() for t in dlg.lists], [1, 1])
        self.assertTrue(dlg.lists[0].topLevelItem(0).text(0).startswith('Dahl'))
        self.assertEqual(dlg.lists[1].topLevelItem(0).text(3), 'Baek')
        dlg.accept()
        self.assertEqual(warned, [])

    def test_a_copy_that_went_wrong_still_lists_the_fields(self):
        rid = self.make('teaching')
        copies, _problem = self.page.new_collection('copies', self.home, ('HCC', 'shift'), 'teaching')
        warned = []
        self.page._warn = warned.append
        plan = {**self.lib.copy_plan(copies, self.uids[0], rid, rid), 'code': 'HCC-001'}
        res = {**hvc.new_result(), 'error': 'space', 'need': 5, 'free': 1, 'skipped': [],
               'carried': 1, 'held_back': [(plan, 'title', [])]}
        self.page._on_copied(copies, res)
        (dlg,) = self.page.findChildren(ui._LeftOutDialog)
        texts = [w.text() for w in dlg.findChildren(ui.QLabel)]
        self.assertTrue(any('room' in t or 'space' in t for t in texts), texts)
        self.assertEqual(dlg.lists[0].topLevelItem(0).text(3),
                         '(could not be checked: the original files cannot be read)')
        dlg.accept()
        self.assertEqual(warned, [])                             # one window, not two
        self.page._on_copied(copies, {**res, 'held_back': []})
        self.assertEqual(len(warned), 1)
        self.assertNotIn('entered', warned[0])
        self.wait()

    def test_told_in_the_dialog_that_fields_go_along(self):
        rid = self.make('research')
        self.lib.set_fields(rid, [self.uids[0]], {'group': 'x'})
        self.page.reload()
        self.show(None)                                          # looking at something else
        seen = []

        def look(dlg):
            said = lambda: 'What was entered' in dlg.about.text()        # noqa: E731
            seen.append((dlg._purpose(), said()))
            dlg.purposes['teaching'].click()
            seen.append(said())
            dlg.purposes['research'].click()
            dlg._choose_plain()
            seen.append(said())
            dlg.anonymous.click()
            seen.append(said())
            dlg.accept()
            return dlg.result()

        def choose(menu, _pos):
            return next(a for a in menu.actions() if a.text() == 'Make a de-identified copy…')
        top = next(self.page.tree.topLevelItem(i).child(k)
                   for i in range(self.page.tree.topLevelItemCount())
                   for k in range(self.page.tree.topLevelItem(i).childCount())
                   if self.page.tree.topLevelItem(i).child(k).data(
                       0, Qt.ItemDataRole.UserRole) == ('root', rid))
        with mock.patch.object(ui._NewCollectionDialog, 'exec', look), \
                mock.patch.object(ui._NewCollectionDialog, '_choose_plain', create=True,
                                  new=lambda d: next(b for b in d.findChildren(ui.QPushButton)
                                                     if b.text() == 'As they are').click()), \
                mock.patch.object(QMenu, 'exec', choose):
            self.page._source_menu(self.page.tree.visualItemRect(top).center())
        self.wait()
        self.assertEqual(seen, [('research', True), False, False, True])
        copies = next(r['id'] for r in self.lib.roots() if r['name'] == 'research de-identified')
        self.assertEqual([s['fields'][copies] for s in self.lib.studies() if copies in s['fields']],
                         [{'group': 'x'}])

    def test_what_was_just_typed_counts_in_the_dialog(self):
        rid = self.make('research')
        self.select(self.uids[0])
        QTest.keyClicks(self.form.editors['group'], 'treated')
        self.assertEqual(self.stored(rid, self.uids[0]), {})
        seen = []

        def look(dlg):
            seen.append('What was entered' in dlg.about.text())
            return dlg.result()
        with mock.patch.object(ui._NewCollectionDialog, 'exec', look):
            self.page.new_collection_dialog(self.uids, 'x', True, 'research')
            self.page.new_collection_dialog(self.uids[1:], 'x', True, 'research')
        self.assertEqual(seen, [True, False])

    def test_dialog(self):
        plain, seen = self.make('teaching'), []

        def look(dlg):
            seen.append((dlg._purpose(), dlg.about_purpose.text()))
            dlg.purposes['research'].setChecked(True)
            dlg.name.setText('Trial')
            dlg.home = self.home
            dlg.accept()
            return dlg.result()

        def choose(menu, _pos):
            return next(a for a in menu.actions() if a.text() == 'Make a de-identified copy…')
        with mock.patch.object(ui._NewCollectionDialog, 'exec', look), \
                mock.patch.object(QMenu, 'exec', choose):
            self.page._source_menu(self.page.tree.visualItemRect(self.page.tree.currentItem()).center())
        self.wait()
        self.assertEqual(seen, [('teaching', ui.STRINGS['en']['lib_pp_teaching_about'])])
        self.assertEqual({r['name']: r['purpose'] for r in self.lib.roots() if r['id'] != plain},
                         {'reading': 'general', 'Trial': 'research'})

    def test_warned_before_unsaved_fields_are_lost(self):
        rid, asked = self.make('research'), []

        def ask(box):
            asked.append(box.text())
        self.select(self.uids[0])
        self.form.editors['group'].setText('A')
        with mock.patch.object(QMessageBox, 'exec', ask):
            self.page.delete_collection_dialog(rid)              # written on the way
            self.assertNotIn('has not been saved', asked[-1])
            path = self.lib.root_path(rid)
            os.rename(path, path + '-unplugged')
            self.form.editors['group'].setText('B')
            self.page.delete_collection_dialog(rid)
        self.assertIn('entered for 1 of its studies has not been saved', asked[-1])


if __name__ == '__main__':
    unittest.main()
