"""Tests for the study index (hv_library).  Qt is not needed.

    python -m unittest discover -s tests
"""

import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hv_library                                   # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_file, write_study      # noqa: E402
from pydicom.uid import generate_uid                # noqa: E402


def as_version_1(db_path):
    """Make an index file look as version 1 wrote it: no study_root.subdir."""
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE old AS SELECT study_uid, root_id, n_files FROM study_root;
        DROP TABLE study_root;
        CREATE TABLE study_root(study_uid TEXT NOT NULL, root_id INTEGER NOT NULL,
                                n_files INTEGER NOT NULL, PRIMARY KEY(study_uid, root_id));
        INSERT INTO study_root SELECT * FROM old;
        DROP TABLE old;
        UPDATE meta SET value='1' WHERE key='schema_version';
    """)
    conn.commit()
    conn.close()


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvlib-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'data')
        os.makedirs(self.data)
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.addCleanup(self.lib.close)

    def add(self, path=None):
        rid, outcome, _detail = self.lib.add_root(path or self.data)
        self.assertIn(outcome, ('added', 'merged'))
        return rid

    def by_uid(self):
        return {s['study_uid']: s for s in self.lib.studies()}


class ScanTests(LibraryCase):
    def test_indexes_studies_series_and_files(self):
        a, a_series = write_study(os.path.join(self.data, 'a'),
                                  series=[(2, 'Axial', 5), (3, 'Coronal', 3)],
                                  patient_name='홍길동', patient_id='P1', sex='M',
                                  birth_date='19680412', study_date='20261223',
                                  study_description='Liver MRI', modality='MR')
        b, _ = write_study(os.path.join(self.data, 'b'), series=[(1, 'PA', 1)],
                           patient_name='HONG^GIL DONG^^^', patient_id='P2', sex='F',
                           age='006M', study_date='20261101', modality='CR')
        rid = self.add()
        res = self.lib.scan_root(rid)
        self.assertEqual((res['files'], res['read'], res['added'], res['removed']), (9, 9, 9, 0))

        st = self.by_uid()
        self.assertEqual(set(st), {a, b})
        self.assertEqual(st[a]['patient_name'], '홍길동')
        self.assertEqual(st[a]['age'], '58')                 # from birth and study date
        self.assertEqual(st[a]['n_series'], 2)
        self.assertEqual(st[a]['n_images'], 8)
        self.assertEqual(st[a]['modalities'], ['MR'])
        self.assertEqual(st[a]['locations'], [(rid, 8)])
        self.assertEqual(st[b]['patient_name'], 'HONG GIL DONG')
        self.assertEqual(st[b]['age'], '6M')
        self.assertEqual(st[a]['status'], hv_library.STATUS_UNREAD)

        series = self.lib.series_of(a, rid)
        self.assertEqual([s['series_uid'] for s in series], a_series)
        self.assertEqual([s['n_images'] for s in series], [5, 3])
        self.assertTrue(series[0]['mid_path'].endswith('IM0003.dcm'))
        self.assertEqual(len(self.lib.study_files(a, rid)), 8)
        self.assertEqual(self.lib.roots()[0]['n_studies'], 2)

    def test_rescan_reads_only_what_changed(self):
        write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 4)])
        rid = self.add()
        self.lib.scan_root(rid)
        self.assertEqual(self.lib.scan_root(rid)['read'], 0)

        write_study(os.path.join(self.data, 'new'), series=[(1, 'Ax', 2)])
        res = self.lib.scan_root(rid)
        self.assertEqual((res['read'], res['added']), (2, 2))
        self.assertEqual(len(self.lib.studies()), 2)

    def test_removed_files_and_returning_study_keep_user_entries(self):
        uid, _ = write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 3)])
        rid = self.add()
        self.lib.scan_root(rid)
        self.lib.set_comment(uid, 'compare with prior')
        self.lib.set_flagged([uid], True)

        os.remove(os.path.join(self.data, 'a', 'S001', 'IM0003.dcm'))
        self.assertEqual(self.lib.scan_root(rid)['removed'], 1)
        self.assertEqual(self.by_uid()[uid]['n_images'], 2)

        parked = os.path.join(self.tmp, 'parked')
        shutil.move(os.path.join(self.data, 'a'), parked)
        self.lib.scan_root(rid)
        self.assertEqual(self.lib.studies(), [])

        shutil.move(parked, os.path.join(self.data, 'a'))
        self.lib.scan_root(rid)
        back = self.by_uid()[uid]
        self.assertEqual(back['comment'], 'compare with prior')
        self.assertTrue(back['flagged'])

    def test_non_dicom_files_are_remembered_not_reread(self):
        write_study(os.path.join(self.data, 'cd', 'img'), series=[(1, 'Ax', 2)], ext='')
        with open(os.path.join(self.data, 'cd', 'img', 'S001', 'NOTES'), 'w') as f:
            f.write('this is not DICOM\n' * 50)
        with open(os.path.join(self.data, 'cd', 'viewer.exe'), 'wb') as f:
            f.write(b'MZ' + b'\0' * 500)
        rid = self.add()
        res = self.lib.scan_root(rid)
        self.assertEqual((res['files'], res['added']), (3, 2))    # .exe never considered
        self.assertEqual(self.lib.scan_root(rid)['read'], 0)
        self.assertEqual(self.lib.roots()[0]['n_files'], 2)

    def test_dcm_wins_is_decided_per_directory(self):
        a, _ = write_study(os.path.join(self.data, 'with_ext'), series=[(1, 'Ax', 2)])
        b, _ = write_study(os.path.join(self.data, 'no_ext'), series=[(1, 'Ax', 2)], ext='')
        rid = self.add()
        self.lib.scan_root(rid)
        self.assertEqual(set(self.by_uid()), {a, b})

    def test_files_without_uids_group_by_folder(self):
        for k in (1, 2):
            write_file(os.path.join(self.data, 'old', f'IM{k}.dcm'), study_uid=None,
                       series_uid=None, instance_number=k)
        rid = self.add()
        self.lib.scan_root(rid)
        st = self.lib.studies()
        self.assertEqual(len(st), 1)
        self.assertEqual((st[0]['n_series'], st[0]['n_images']), (1, 2))

    def test_same_instance_twice_is_opened_once(self):
        study, series, sop = generate_uid(), generate_uid(), generate_uid()
        for name in ('IM1.dcm', 'copy of IM1.dcm'):
            write_file(os.path.join(self.data, 'a', name), study_uid=study,
                       series_uid=series, sop_uid=sop)
        rid = self.add()
        self.lib.scan_root(rid)
        self.assertEqual(len(self.lib.study_files(study, rid)), 1)

    def test_one_study_is_found_without_reading_the_whole_folder(self):
        """Asked for every study when many are copied or exported, and on every
        click in the list: with 500,000 files it took 0.1 s each time."""
        study, _series = write_study(os.path.join(self.data, 'a'))
        rid = self.add()
        self.lib.scan_root(rid)
        cid = self.lib.create_collection('Mine', os.path.join(self.tmp, 'col'))
        conn, asked = self.lib._conn(), []
        conn.set_trace_callback(asked.append)
        self.lib.study_files(study, rid)
        self.lib.series_of(study, rid)
        self.lib.export_plan(study, rid)
        self.lib.copy_plan(cid, study, rid)
        self.lib.trash_list(cid, study)
        conn.set_trace_callback(None)
        asked = [q for q in asked if 'file f' in q]
        self.assertEqual(len(asked), 6)
        for question in asked:
            plan = ' / '.join(r[3] for r in conn.execute('EXPLAIN QUERY PLAN ' + question))
            self.assertIn('INDEX file_series', plan)

    def test_cancel_keeps_a_consistent_partial_index(self):
        write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 40)])
        rid = self.add()
        cancel = threading.Event()

        def progress(done, total, _committed):
            if done >= hv_library._BATCH:
                cancel.set()

        res = self.lib.scan_root(rid, progress=progress, cancel=cancel)
        self.assertTrue(res['cancelled'])
        self.assertEqual(self.lib.studies()[0]['n_images'], hv_library._BATCH)
        self.assertIsNone(self.lib.roots()[0]['last_scan'])
        res = self.lib.scan_root(rid)                         # picks up the rest
        self.assertEqual(res['read'], 40 - hv_library._BATCH)
        self.assertEqual(self.lib.studies()[0]['n_images'], 40)


class SubfolderTests(LibraryCase):
    def test_the_folder_of_each_study_is_recorded(self):
        deep, _ = write_study(os.path.join(self.data, 'group A', 'case 1'),
                              series=[(1, 'Ax', 2), (2, 'Cor', 2)])
        one_series, _ = write_study(os.path.join(self.data, 'group A', 'case 2'),
                                    series=[(1, 'Ax', 2)])
        top = generate_uid()
        write_file(os.path.join(self.data, 'loose.dcm'), study_uid=top, series_uid=generate_uid())
        spread = generate_uid()                     # one study, files in two branches
        for folder in ('x', 'y'):
            write_file(os.path.join(self.data, folder, 'im.dcm'), study_uid=spread,
                       series_uid=generate_uid())
        rid = self.add()
        self.lib.scan_root(rid)
        st = self.by_uid()
        self.assertEqual(st[deep]['subdirs'], {rid: 'group A/case 1'})
        # A study of one series lies in that series' folder.
        self.assertEqual(st[one_series]['subdirs'], {rid: 'group A/case 2/S001'})
        self.assertEqual(st[top]['subdirs'], {rid: ''})
        self.assertEqual(st[spread]['subdirs'], {rid: ''})

    def test_common_folder_of_sorted_paths(self):
        f = hv_library._common_dir
        self.assertEqual(f('a/b/1.dcm', 'a/b/1.dcm'), 'a/b')
        self.assertEqual(f('a/b1/x', 'a/b2/y'), 'a')            # not 'a/b'
        self.assertEqual(f('a/b/x', 'a/bb/y'), 'a')
        self.assertEqual(f('x.dcm', 'y.dcm'), '')
        self.assertEqual(f('가/나1/x', '가/나2/y'), '가')

    def test_folding_an_inner_folder_into_an_outer_one_moves_the_subfolder(self):
        uid, _ = write_study(os.path.join(self.data, 'in', 'case'), series=[(1, 'A', 2), (2, 'B', 2)])
        inner = self.add(os.path.join(self.data, 'in'))
        self.lib.scan_root(inner)
        self.assertEqual(self.by_uid()[uid]['subdirs'], {inner: 'case'})
        outer = self.add(self.data)
        self.assertEqual(self.by_uid()[uid]['subdirs'], {outer: 'in/case'})


class ExecutorTests(LibraryCase):
    def test_reads_through_an_executor(self):
        uid, _ = write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 100)])
        rid = self.add()
        with ThreadPoolExecutor(3) as ex:
            res = self.lib.scan_root(rid, get_executor=lambda: ex)
        self.assertEqual(res['added'], 100)
        self.assertEqual(self.by_uid()[uid]['n_images'], 100)

    def test_falls_back_when_the_executor_breaks(self):
        uid, _ = write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 100)])
        rid = self.add()
        ex = ThreadPoolExecutor(2)
        calls, discarded = [], []

        def get_executor():
            calls.append(1)
            if len(calls) == 2:
                ex.shutdown(wait=True)          # later submits now raise
            return ex

        res = self.lib.scan_root(rid, get_executor=get_executor,
                                 discard_executor=discarded.append)
        self.assertEqual(res['added'], 100)
        self.assertEqual(self.by_uid()[uid]['n_images'], 100)
        self.assertEqual(discarded, [ex])


class RootTests(LibraryCase):
    def test_overlapping_folders_are_never_indexed_twice(self):
        uid, _ = write_study(os.path.join(self.data, 'year', 'dec'), series=[(1, 'Ax', 3)])
        inner = os.path.join(self.data, 'year', 'dec')
        rid, outcome, _ = self.lib.add_root(inner)
        self.assertEqual(outcome, 'added')
        self.lib.scan_root(rid)

        self.assertEqual(self.lib.add_root(inner + os.sep)[:2], (rid, 'exists'))
        deeper = os.path.join(inner, 'S001')
        self.assertEqual(self.lib.add_root(deeper)[:2], (rid, 'inside'))

        outer, outcome, n = self.lib.add_root(os.path.join(self.data, 'year'))
        self.assertEqual((outcome, n), ('merged', 1))
        self.assertEqual([r['id'] for r in self.lib.roots()], [outer])
        self.assertEqual(self.by_uid()[uid]['locations'], [(outer, 3)])
        self.assertEqual(self.lib.scan_root(outer)['read'], 0)   # rows were carried over
        self.assertEqual(len(self.lib.study_files(uid, outer)), 3)

    def test_unplugged_folder_stays_listed_as_offline(self):
        uid, _ = write_study(os.path.join(self.data, 'usb', 'a'), series=[(1, 'Ax', 2)])
        usb = os.path.join(self.data, 'usb')
        rid = self.add(usb)
        self.lib.scan_root(rid)

        os.rename(usb, usb + '-unplugged')
        self.assertTrue(self.lib.scan_root(rid)['offline'])
        st = self.by_uid()[uid]
        self.assertEqual(st['n_images'], 2)
        self.assertFalse(self.lib.roots()[0]['online'])
        self.assertIsNone(self.lib.pick_root(st['locations']))

        os.rename(usb + '-unplugged', usb)
        self.lib.refresh_online()
        self.assertEqual(self.lib.pick_root(st['locations']), rid)

    def test_study_in_two_folders_is_one_row(self):
        tags = dict(series=[(1, 'Ax', 4)], study_uid=generate_uid())
        write_study(os.path.join(self.data, 'one', 'a'), **tags)
        write_study(os.path.join(self.data, 'two', 'a'), **tags)
        shutil.rmtree(os.path.join(self.data, 'two', 'a', 'S001'))
        write_study(os.path.join(self.data, 'two', 'a'), series=[(1, 'Ax', 2)],
                    study_uid=tags['study_uid'])
        r1 = self.add(os.path.join(self.data, 'one'))
        r2 = self.add(os.path.join(self.data, 'two'))
        self.lib.scan_root(r1)
        self.lib.scan_root(r2)
        st = self.lib.studies()
        self.assertEqual(len(st), 1)
        self.assertEqual(sorted(st[0]['locations']), [(r1, 4), (r2, 2)])
        self.assertEqual(self.lib.pick_root(st[0]['locations']), r1)        # most files
        self.assertEqual(self.lib.pick_root(st[0]['locations'], prefer=r2), r2)

        self.lib.remove_root(r1)
        self.assertEqual(self.lib.studies()[0]['locations'], [(r2, 2)])
        self.lib.remove_root(r2)
        self.assertEqual(self.lib.studies(), [])
        self.assertTrue(os.path.isdir(os.path.join(self.data, 'one', 'a')))  # files untouched


class UserDataTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.uid, _ = write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 2)])
        self.rid = self.add()
        self.lib.scan_root(self.rid)

    def test_status_star_memo_tags(self):
        self.lib.mark_opened(self.uid)
        self.assertEqual(self.by_uid()[self.uid]['status'], hv_library.STATUS_ACTIVE)
        self.lib.set_status([self.uid], hv_library.STATUS_DONE)
        self.lib.mark_opened(self.uid)                       # does not reopen a finished study
        self.lib.set_flagged([self.uid], True)
        self.lib.set_comment(self.uid, 'S6 lesion')
        self.lib.set_tags(self.uid, ' HCC ; LR-4,, HCC ')
        st = self.by_uid()[self.uid]
        self.assertEqual(st['status'], hv_library.STATUS_DONE)
        self.assertTrue(st['flagged'])
        self.assertEqual(st['comment'], 'S6 lesion')
        self.assertEqual(st['tags'], 'HCC, LR-4')
        self.assertIsNotNone(st['opened_at'])

    def test_rebuild_keeps_entries_and_wipe_removes_them(self):
        self.lib.set_comment(self.uid, 'keep me')
        self.lib.clear_index()
        self.assertEqual(self.lib.studies(), [])
        self.assertEqual(len(self.lib.roots()), 1)
        self.lib.scan_root(self.rid)
        self.assertEqual(self.by_uid()[self.uid]['comment'], 'keep me')

        self.lib.wipe()
        self.assertEqual((self.lib.studies(), self.lib.roots()), ([], []))
        with open(self.lib.db_path, 'rb') as f:
            self.assertNotIn(b'keep me', f.read())
        self.assertTrue(os.path.exists(os.path.join(self.data, 'a', 'S001', 'IM0001.dcm')))

    def test_writes_from_another_thread(self):
        seen = []

        def worker():
            self.lib.set_comment(self.uid, 'from a thread')
            seen.append(self.by_uid()[self.uid]['comment'])
            self.lib.close()

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(seen, ['from a thread'])
        self.assertEqual(self.by_uid()[self.uid]['comment'], 'from a thread')


class FilterTests(LibraryCase):
    """Saved filters of the study list."""

    def setUp(self):
        super().setUp()
        write_study(os.path.join(self.data, 'a', 'b'), series=[(1, 'Ax', 2)])
        write_study(os.path.join(self.data, 'c'), series=[(1, 'Ax', 2)])
        self.rid = self.add()
        self.lib.scan_root(self.rid)

    def views(self, lib=None):
        return {f['name']: f['view'] for f in (lib or self.lib).filters()}

    def test_what_is_saved_comes_back(self):
        self.assertEqual(self.lib.filters(), [])
        self.lib.save_filter('간 CT', ('quick', 'all'), '간 liver', 7, {'CT', 'MR'})
        self.lib.save_filter('here', ('root', self.rid), 'x')
        self.lib.save_filter('below', ('dir', self.rid, 'a/b'), mods=['CT'])
        self.assertEqual(self.lib.filters(), [
            {'name': '간 CT', 'view': ('quick', 'all'), 'text': '간 liver', 'days': 7,
             'mods': {'CT', 'MR'}},
            {'name': 'here', 'view': ('root', self.rid), 'text': 'x', 'days': None, 'mods': set()},
            {'name': 'below', 'view': ('dir', self.rid, 'a/b'), 'text': '', 'days': None,
             'mods': {'CT'}}])

    def test_replace_rename_delete(self):
        for name in ('one', 'two', 'three'):
            self.lib.save_filter(name, ('quick', 'all'), name)
        self.lib.save_filter('two', ('quick', 'today'), 'other')
        self.assertEqual([(f['name'], f['text']) for f in self.lib.filters()],     # in its place
                         [('one', 'one'), ('two', 'other'), ('three', 'three')])
        self.assertFalse(self.lib.rename_filter('one', 'three'))
        self.assertTrue(self.lib.rename_filter('one', 'uno'))
        self.lib.delete_filter('two')
        self.assertEqual(list(self.views()), ['uno', 'three'])

    def test_a_folder_taken_off_the_list_and_added_again(self):
        self.lib.save_filter('f', ('dir', self.rid, 'a'), 'x')
        self.lib.remove_root(self.rid)
        self.assertEqual(self.views(), {'f': None})
        other = os.path.join(self.tmp, 'other')
        os.makedirs(other)
        self.assertEqual(self.add(other), self.rid)              # ids are used again
        self.assertEqual(self.views(), {'f': None})
        rid = self.add()
        self.assertEqual(self.views(), {'f': ('dir', rid, 'a')})

    def test_a_folder_that_becomes_part_of_another(self):
        self.lib.save_filter('all of it', ('root', self.rid), 'x')
        self.lib.save_filter('part', ('dir', self.rid, 'a'), 'x')
        rid = self.add(self.tmp)
        self.assertEqual(self.views(), {'all of it': ('dir', rid, 'data'), 'part': ('dir', rid, 'data/a')})

    def test_kept_when_the_index_is_rebuilt_and_gone_after_wipe(self):
        self.lib.save_filter('f', ('quick', 'all'), 'x')
        self.lib.clear_index()
        self.assertEqual(list(self.views()), ['f'])
        self.lib.wipe()
        self.assertEqual(self.lib.filters(), [])

    def test_unreadable_ones_do_no_harm(self):
        for stored in ('{', '[1, {"text": "x"}]', 'null', '{"name": "x"}'):
            self.lib.set_setting('filters', stored)
            self.assertEqual(self.lib.filters(), [], stored)
        self.lib.set_setting('filters', '[{"name": "x", "days": "7", "mods": null}]')
        self.assertEqual(self.lib.filters(), [
            {'name': 'x', 'view': ('quick', 'all'), 'text': '', 'days': None, 'mods': set()}])


class StorageTests(LibraryCase):
    def test_damaged_database_is_set_aside(self):
        path = os.path.join(self.tmp, 'bad', 'library.db')
        os.makedirs(os.path.dirname(path))
        with open(path, 'wb') as f:
            f.write(b'this is not a sqlite file' * 100)
        lib = Library(path)
        self.addCleanup(lib.close)
        self.assertEqual(lib.roots(), [])
        self.assertTrue(any('.damaged-' in n for n in os.listdir(os.path.dirname(path))))

    def test_newer_schema_drops_the_cache_but_not_the_user_data(self):
        uid, _ = write_study(os.path.join(self.data, 'a'), series=[(1, 'Ax', 2)])
        rid = self.add()
        self.lib.scan_root(rid)
        self.lib.set_comment(uid, 'still here')
        self.lib.close()

        conn = sqlite3.connect(self.lib.db_path)
        conn.execute("UPDATE meta SET value='0' WHERE key='schema_version'")
        conn.commit()
        conn.close()

        lib = Library(self.lib.db_path)
        self.addCleanup(lib.close)
        self.assertEqual(lib.studies(), [])
        self.assertEqual([r['id'] for r in lib.roots()], [rid])
        lib.scan_root(rid)
        self.assertEqual(lib.studies()[0]['comment'], 'still here')

    def test_version_1_index_is_upgraded_without_reading_files_again(self):
        uid, _ = write_study(os.path.join(self.data, 'grp', 'a'), series=[(1, 'Ax', 2), (2, 'Co', 2)])
        rid = self.add()
        self.lib.scan_root(rid)
        self.lib.set_comment(uid, 'still here')
        self.lib.close()
        as_version_1(self.lib.db_path)

        lib = Library(self.lib.db_path)
        self.addCleanup(lib.close)
        st = lib.studies()
        self.assertEqual([(s['study_uid'], s['comment'], s['n_images']) for s in st],
                         [(uid, 'still here', 4)])
        self.assertEqual(st[0]['subdirs'], {rid: 'grp/a'})
        self.assertEqual(lib.scan_root(rid)['read'], 0)


class PortableTests(LibraryCase):
    """Export / import, and a library file that is moved with its folders."""

    def setUp(self):
        super().setUp()
        # <tmp>/usb/HV            the program's folder; the library is exported here
        # <tmp>/usb/HV/cases      a DICOM folder below it
        # <tmp>/usb/DICOM         a DICOM folder beside it
        self.usb = os.path.join(self.tmp, 'usb')
        self.inner = os.path.join(self.usb, 'HV', 'cases')
        self.beside = os.path.join(self.usb, 'DICOM')
        self.uid_in, _ = write_study(os.path.join(self.inner, 'a'), series=[(1, 'Ax', 3)])
        self.uid_out, _ = write_study(os.path.join(self.beside, 'b'), series=[(1, 'Ax', 2)])
        for folder in (self.inner, self.beside):
            self.lib.scan_root(self.add(folder))
        self.lib.set_comment(self.uid_in, 'S6 lesion')
        self.lib.set_flagged([self.uid_out], True)
        self.exported = self.lib.export_to(
            os.path.join(self.usb, 'HV', hv_library.PORTABLE_NAME))

    def open(self, path):
        lib = Library(path)
        self.addCleanup(lib.close)
        return lib

    def test_export_is_one_complete_file(self):
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.exported))),
                         sorted(['cases', hv_library.PORTABLE_NAME]))
        lib = self.open(self.exported)
        self.assertEqual({s['study_uid'] for s in lib.studies()}, {self.uid_in, self.uid_out})
        self.assertEqual({r['path'] for r in lib.roots()}, {self.inner, self.beside})
        with self.assertRaises(ValueError):
            lib.export_to(self.exported)                   # onto itself

    def test_moved_drive_is_followed(self):
        moved = os.path.join(self.tmp, 'other-drive')
        os.rename(self.usb, moved)                          # same layout, new location
        lib = self.open(os.path.join(moved, 'HV', hv_library.PORTABLE_NAME))
        self.assertEqual({r['path'] for r in lib.roots()},
                         {os.path.join(moved, 'HV', 'cases'), os.path.join(moved, 'DICOM')})
        by_uid = {s['study_uid']: s for s in lib.studies()}
        self.assertEqual(by_uid[self.uid_in]['comment'], 'S6 lesion')
        self.assertTrue(by_uid[self.uid_out]['flagged'])
        for uid, st in by_uid.items():
            files = lib.study_files(uid, st['locations'][0][0])
            self.assertTrue(files and all(os.path.isfile(f) for f in files))
        for r in lib.roots():                               # nothing has to be read again
            res = lib.scan_root(r['id'])
            self.assertEqual((res['read'], res['removed'], res['offline']), (0, 0, False))

    def test_saved_filters_move_with_their_folders(self):
        inner = next(r['id'] for r in self.lib.roots() if r['path'] == self.inner)
        self.lib.save_filter('in', ('dir', inner, 'a'), 'x')
        self.lib.save_filter('all', ('quick', 'all'), 'y')
        self.lib.export_to(self.exported)
        moved = os.path.join(self.tmp, 'other-drive')
        os.rename(self.usb, moved)
        portable = os.path.join(moved, 'HV', hv_library.PORTABLE_NAME)
        lib = self.open(portable)
        rid = next(r['id'] for r in lib.roots() if r['path'] == os.path.join(moved, 'HV', 'cases'))
        self.assertEqual([(f['name'], f['view']) for f in lib.filters()],
                         [('in', ('dir', rid, 'a')), ('all', ('quick', 'all'))])
        lib.close()
        # and into another library, which has one of these names and one of the filters
        new = self.open(os.path.join(self.tmp, 'new', 'library.db'))
        new.save_filter('in', ('quick', 'today'), 'mine')
        new.save_filter('mine', ('quick', 'all'), 'y')
        for _again in range(2):
            new.import_from(portable)
            rid = next(r['id'] for r in new.roots() if r['path'] == os.path.join(moved, 'HV', 'cases'))
            self.assertEqual([(f['name'], f['view'], f['text']) for f in new.filters()], [
                ('in', ('quick', 'today'), 'mine'), ('mine', ('quick', 'all'), 'y'),
                ('in (2)', ('dir', rid, 'a'), 'x')])

    def test_folder_beside_is_not_swapped_for_a_lookalike(self):
        # Only the program folder is copied; DICOM stays where it was and an
        # unrelated folder has the same name beside the copy.
        there = os.path.join(self.tmp, 'pc2')
        shutil.copytree(os.path.join(self.usb, 'HV'), os.path.join(there, 'HV'))
        os.makedirs(os.path.join(there, 'DICOM', 'b'))
        path = os.path.join(there, 'HV', hv_library.PORTABLE_NAME)
        lib = Library(path)
        self.assertEqual({r['path'] for r in lib.roots()},
                         {os.path.join(there, 'HV', 'cases'), self.beside})
        lib.close()

        # Opening it there did not forget where the folder was relative to the
        # file: once the original is gone and the real one is beside the copy
        # (the stick on another PC), it is found.
        shutil.rmtree(os.path.join(there, 'DICOM'))
        shutil.copytree(self.beside, os.path.join(there, 'DICOM'))
        shutil.rmtree(self.usb)
        lib = Library(path)
        self.assertEqual({r['path'] for r in lib.roots()},
                         {os.path.join(there, 'HV', 'cases'), os.path.join(there, 'DICOM')})
        lib.close()

        # ...but a folder that only has the right name is not taken for it
        shutil.rmtree(os.path.join(there, 'DICOM', 'b', 'S001'))
        further = os.path.join(self.tmp, 'pc3')
        shutil.copytree(there, further)
        shutil.rmtree(there)
        lib = self.open(os.path.join(further, 'HV', hv_library.PORTABLE_NAME))
        self.assertEqual({r['path'] for r in lib.roots()},
                         {os.path.join(further, 'HV', 'cases'), os.path.join(there, 'DICOM')})

    def test_library_folder_itself_as_a_folder(self):
        # rel '.' and '..' always exist next to a copied file: they must not
        # be mistaken for the registered folder.
        home = os.path.join(self.tmp, 'q', 'HV')
        uid, _ = write_study(os.path.join(home, 's'), series=[(1, 'Ax', 2)])
        lib = Library(os.path.join(home, 'lib.db'))
        lib.scan_root(lib.add_root(home)[0])
        lib.scan_root(lib.add_root(os.path.join(self.tmp, 'q2'))[0])     # rel '../../q2', empty
        lib.close()
        os.makedirs(os.path.join(self.tmp, 'r', 'deep'))
        copy = os.path.join(self.tmp, 'r', 'deep', 'lib.db')
        shutil.copy(os.path.join(home, 'lib.db'), copy)
        lib = self.open(copy)
        self.assertEqual({r['path'] for r in lib.roots()}, {home, os.path.join(self.tmp, 'q2')})
        mine = self.open(os.path.join(self.tmp, 'pc2', 'library.db'))
        res = mine.import_from(copy)
        self.assertEqual({mine.root_path(r) for r in res['roots']},
                         {home, os.path.join(self.tmp, 'q2')})
        self.assertEqual([s['study_uid'] for s in mine.studies()], [uid])

        # The folder really moved with the file (its indexed files are there):
        # followed, while the empty one that has nothing to recognise stays.
        lib.close()
        shutil.copytree(os.path.join(home, 's'), os.path.join(self.tmp, 'r', 'deep', 's'))
        shutil.rmtree(os.path.join(self.tmp, 'q'))
        lib = self.open(copy)
        self.assertEqual({r['path'] for r in lib.roots()},
                         {os.path.join(self.tmp, 'r', 'deep'), os.path.join(self.tmp, 'q2')})

    def test_moved_folder_never_lands_on_another_folder(self):
        a, b = os.path.join(self.tmp, 'x', 'a'), os.path.join(self.tmp, 'x', 'a', 'b')
        clash = lambda path, others: hv_library._overlaps(
            path, 'folder', [(o, 'folder') for o in others])
        self.assertTrue(clash(a, [b]))
        self.assertTrue(clash(b, [a]))
        self.assertTrue(clash(a.upper() if os.name == 'nt' else a, [a]))
        self.assertFalse(clash(a + '2', [a, b]))
        # A collection may lie inside a registered folder, not the reverse.
        self.assertFalse(hv_library._overlaps(b, 'collection', [(a, 'folder')]))
        self.assertFalse(hv_library._overlaps(a, 'folder', [(b, 'collection')]))
        self.assertTrue(hv_library._overlaps(b, 'folder', [(a, 'collection')]))

    def test_unusable_portable_file_is_left_alone(self):
        path = os.path.join(self.tmp, 'bad', hv_library.PORTABLE_NAME)
        os.makedirs(os.path.dirname(path))
        with open(path, 'wb') as f:
            f.write(b'this is not a sqlite file' * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            Library(path, set_aside=False)
        self.assertEqual(os.listdir(os.path.dirname(path)), [hv_library.PORTABLE_NAME])
        with self.assertRaises(ValueError):
            self.lib.import_from(path)
        os.remove(path)                                     # no handle left on it

    def test_import_sees_entries_still_in_the_wal(self):
        src = Library(self.exported)                        # in use: WAL mode, not checkpointed
        self.addCleanup(src.close)
        src.set_comment(self.uid_out, 'typed a second ago')
        before = sorted(os.listdir(os.path.dirname(self.exported)))
        mine = self.open(os.path.join(self.tmp, 'pc2', 'library.db'))
        mine.import_from(self.exported)
        self.assertEqual({s['study_uid']: s['comment'] for s in mine.studies()}[self.uid_out],
                         'typed a second ago')
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.exported))), before)

    def test_folders_that_arrive_later_are_found(self):
        there = os.path.join(self.tmp, 'pc2')
        os.makedirs(os.path.join(there, 'HV'))
        shutil.copy(self.exported, os.path.join(there, 'HV'))
        shutil.copytree(self.beside, os.path.join(self.tmp, 'keep'))
        shutil.rmtree(self.usb)                             # the original places are gone
        path = os.path.join(there, 'HV', hv_library.PORTABLE_NAME)
        lib = Library(path)
        self.assertEqual({r['path'] for r in lib.roots()}, {self.inner, self.beside})
        lib.refresh_online()
        self.assertFalse(any(r['online'] for r in lib.roots()))
        self.assertEqual(len(lib.studies()), 2)             # still listed
        lib.close()

        shutil.copytree(os.path.join(self.tmp, 'keep'), os.path.join(there, 'DICOM'))
        lib = self.open(path)
        self.assertEqual({r['path'] for r in lib.roots()},
                         {self.inner, os.path.join(there, 'DICOM')})

    def test_index_from_before_relative_paths(self):
        self.lib.close()
        conn = sqlite3.connect(self.lib.db_path)
        conn.execute("ALTER TABLE root DROP COLUMN rel")
        conn.commit()
        conn.close()
        lib = self.open(self.lib.db_path)
        self.assertEqual({r['path'] for r in lib.roots()}, {self.inner, self.beside})
        rels = [r[0] for r in lib._conn().execute("SELECT rel FROM root")]
        self.assertTrue(all(rel and rel.startswith('..') for rel in rels), rels)

    def test_import_merges_folders_index_and_entries(self):
        moved = os.path.join(self.tmp, 'other-drive')
        os.rename(self.usb, moved)
        src = os.path.join(moved, 'HV', hv_library.PORTABLE_NAME)

        mine = self.open(os.path.join(self.tmp, 'pc2', 'library.db'))
        own_uid, _ = write_study(os.path.join(self.data, 'c'), series=[(1, 'Ax', 2)])
        mine.scan_root(mine.add_root(self.data)[0])
        mine.set_status([self.uid_in], hv_library.STATUS_DONE)   # known here before its files are
        mine.set_tags(self.uid_in, 'HCC')

        res = mine.import_from(src)
        self.assertEqual(len(res['roots']), 2)
        self.assertEqual(res['entries'], 2)
        by_uid = {s['study_uid']: s for s in mine.studies()}       # listed before any scan
        self.assertEqual(set(by_uid), {own_uid, self.uid_in, self.uid_out})
        self.assertEqual(by_uid[self.uid_in]['comment'], 'S6 lesion')
        self.assertEqual(by_uid[self.uid_in]['status'], hv_library.STATUS_DONE)
        self.assertEqual(by_uid[self.uid_in]['tags'], 'HCC')
        self.assertTrue(by_uid[self.uid_out]['flagged'])
        self.assertEqual(by_uid[self.uid_in]['n_images'], 3)
        for rid in res['roots']:
            self.assertTrue(os.path.isdir(mine.root_path(rid)))
            self.assertEqual(mine.scan_root(rid)['read'], 0)

        again = mine.import_from(src)                              # nothing new the second time
        self.assertEqual((again['roots'], again['entries']), ([], 0))
        self.assertEqual(sorted(again['scan']), sorted(res['roots']))   # still rescanned
        self.assertEqual(len(mine.roots()), 3)
        self.assertEqual(sorted(os.listdir(os.path.dirname(src))),   # the source is as it was
                         sorted(['cases', hv_library.PORTABLE_NAME]))

    def test_import_takes_over_the_index_of_a_version_1_file(self):
        # A file exported before study_root.subdir existed: its studies are
        # still listed at once, with their subfolders, and nothing is read again.
        as_version_1(self.exported)
        mine = self.open(os.path.join(self.tmp, 'pc2', 'library.db'))
        res = mine.import_from(self.exported)
        by_uid = {s['study_uid']: s for s in mine.studies()}       # before any scan
        self.assertEqual(set(by_uid), {self.uid_in, self.uid_out})
        self.assertEqual(list(by_uid[self.uid_in]['subdirs'].values()), ['a/S001'])
        self.assertEqual(list(by_uid[self.uid_out]['subdirs'].values()), ['b/S001'])
        self.assertEqual(by_uid[self.uid_in]['comment'], 'S6 lesion')
        for rid in res['roots']:
            self.assertEqual(mine.scan_root(rid)['read'], 0)

    def test_import_rejects_other_files(self):
        other = os.path.join(self.tmp, 'other.db')
        conn = sqlite3.connect(other)
        conn.execute("CREATE TABLE t(x)")
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            self.lib.import_from(other)
        with self.assertRaises(ValueError):
            self.lib.import_from(self.lib.db_path)
        with self.assertRaises(OSError):
            self.lib.import_from(os.path.join(self.tmp, 'missing.db'))
        self.assertEqual(len(self.lib.roots()), 2)


if __name__ == '__main__':
    unittest.main()
