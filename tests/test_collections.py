"""Tests for collections (hv_collection and the Library side).  Qt is not needed."""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hv_collection as hvc                         # noqa: E402
import hv_library                                   # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_file, write_study      # noqa: E402


def tree(folder):
    """{relative path: content hash} of everything below a folder."""
    out = {}
    for d, _dirs, files in os.walk(folder):
        for n in files:
            path = os.path.join(d, n)
            with open(path, 'rb') as f:
                out[os.path.relpath(path, folder).replace(os.sep, '/')] = \
                    hashlib.sha1(f.read()).hexdigest()
    return out


class CollectionCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvcol-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'data')
        self.home = os.path.join(self.tmp, 'HwangViewer Library')
        os.makedirs(self.data)
        self.lib = self.library('library')

    def library(self, name):
        lib = Library(os.path.join(self.tmp, name, 'library.db'))
        self.addCleanup(lib.close)
        return lib

    def folder(self, path=None, lib=None):
        """Register and scan a folder -> root id."""
        lib = lib or self.lib
        rid, outcome, _d = lib.add_root(path or self.data)
        self.assertIn(outcome, ('added', 'merged'))
        lib.scan_root(rid)
        return rid

    def copy(self, cid, uid, src, lib=None, **kw):
        lib = lib or self.lib
        plan = lib.copy_plan(cid, uid, src)
        res = hvc.copy_studies(lib.root_path(cid), [plan],
                               lambda p: lib.register_copy(cid, p), **kw)
        lib.scan_root(cid)
        return res

    def studies(self, lib=None):
        return {s['study_uid']: s for s in (lib or self.lib).studies()}

    def manifest(self, cid, lib=None):
        with open(os.path.join((lib or self.lib).root_path(cid), 'collection.json'),
                  encoding='utf-8') as f:
            return json.load(f)


class NameTests(unittest.TestCase):
    def test_names_windows_accepts(self):
        self.assertEqual(hvc.collection_dir_name('HCC: LI-RADS 4/5?'), 'HCC LI-RADS 4 5')
        self.assertEqual(hvc.collection_dir_name('con'), 'con_')
        self.assertEqual(hvc.collection_dir_name('CON.1'), 'CON 1')
        self.assertEqual(hvc.collection_dir_name(' .hidden. '), 'hidden')
        self.assertEqual(hvc.collection_dir_name('...'), '')
        self.assertEqual(hvc.safe_name('a\tb\x00c', 9), 'a b c')
        self.assertLessEqual(len(hvc.collection_dir_name('가' * 300)), 40)
        name = hvc.study_dir_name('홍길동', '1', '20260101', '1.2.3')
        self.assertRegex(name, r'^홍길동_20260101_[0-9a-f]{8}$')
        self.assertRegex(hvc.study_dir_name('', 'P/1', '', '1.2.3'), r'^P 1_[0-9a-f]{8}$')
        self.assertRegex(hvc.series_dir_name(8, 'HBP: 20m', '1.2'), r'^0008_HBP 20m_[0-9a-f]{8}$')
        # The longest path below a collection stays clear of the 260 limit.
        deep = os.path.join(hvc.collection_dir_name('x' * 99), hvc.study_dir_name('x' * 99, '', '20260101', '1'),
                            hvc.series_dir_name(9999, 'x' * 99, '1'), hvc.file_name('1'))
        self.assertLess(len(deep), 150)

    def test_synced_folders_are_recognised(self):
        with mock.patch.dict(os.environ, {'OneDriveCommercial': os.path.join(os.sep, 'u', 'Cloud')}):
            self.assertTrue(hvc.synced_folder(os.path.join(os.sep, 'u', 'Cloud', 'Documents')))
            self.assertFalse(hvc.synced_folder(os.path.join(os.sep, 'u', 'Cloudy')))
        self.assertTrue(hvc.synced_folder(os.path.join(os.sep, 'u', 'OneDrive - Hospital', 'x')))
        self.assertFalse(hvc.synced_folder(os.path.join(os.sep, 'u', 'Documents')))


class CreateTests(CollectionCase):
    def test_a_collection_is_a_folder_with_its_name(self):
        cid = self.lib.create_collection('HCC: LI-RADS', self.home)
        root = self.lib.roots()[0]
        self.assertEqual((root['kind'], root['name'], root['n_studies']),
                         ('collection', 'HCC: LI-RADS', 0))
        self.assertEqual(root['path'], os.path.join(self.home, 'HCC LI-RADS'))
        self.assertEqual(self.manifest(cid)['name'], 'HCC: LI-RADS')
        self.assertTrue(hvc.is_collection(root['path']))

    def test_no_collection_over_an_existing_folder_or_without_a_name(self):
        os.makedirs(os.path.join(self.home, 'mine'))
        with open(os.path.join(self.home, 'mine', 'notes.txt'), 'w') as f:
            f.write('x')
        before = tree(self.home)
        with self.assertRaises(FileExistsError):
            self.lib.create_collection('mine', self.home)
        for name in ('', '  ', '///'):
            with self.assertRaises(ValueError):
                self.lib.create_collection(name, self.home)
        cid = self.lib.create_collection('one', self.home)
        with self.assertRaises(ValueError):
            self.lib.create_collection('two', self.lib.root_path(cid))
        self.assertEqual(len(self.lib.roots()), 1)
        self.assertEqual({k: v for k, v in tree(self.home).items() if k.startswith('mine')}, before)


class CopyTests(CollectionCase):
    def setUp(self):
        super().setUp()
        self.kim, self.kim_series = write_study(
            os.path.join(self.data, 'kim'), series=[(2, 'T2', 3), (9, 'Arterial', 4)],
            patient_name='김영희', patient_id='P1', study_date='20261201', modality='MR')
        self.lee, _ = write_study(os.path.join(self.data, 'lee'), series=[(1, 'Lung', 5)],
                                  ext='', patient_name='LEE^CHUL', patient_id='P2')
        self.src = self.folder()
        self.cid = self.lib.create_collection('set', self.home)

    def test_copies_once_and_leaves_the_originals_alone(self):
        before = tree(self.data)
        seen = []
        res = self.copy(self.cid, self.kim, self.src, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual((res['new'], res['old'], res['failed'], res['error']), (7, 0, 0, None))
        self.assertEqual((seen[0], seen[-1]), ((0, 7), (7, 7)))
        self.assertEqual(tree(self.data), before)

        # The same bytes, in folders that say what they are.
        copied = tree(self.lib.root_path(self.cid))
        self.assertEqual(sorted(h for n, h in copied.items() if n.endswith('.dcm')),
                         sorted(h for n, h in before.items() if n.startswith('kim/')))
        self.assertEqual(len({n.split('/')[0] for n in copied if '/' in n}), 1)
        self.assertTrue(all(n.startswith('김영희_20261201_') for n in copied if '/' in n))
        self.assertFalse([n for n in copied if hvc._PART in n])

        row = self.studies()[self.kim]
        self.assertEqual(sorted(row['locations']), sorted([(self.src, 7), (self.cid, 7)]))
        self.assertEqual([s['n_images'] for s in self.lib.series_of(self.kim, self.cid)], [3, 4])
        self.assertEqual(len(self.lib.study_files(self.kim, self.cid)), 7)

        res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['old']), (0, 7))
        self.assertEqual(tree(self.lib.root_path(self.cid)), copied)

    def test_a_study_that_grew_is_completed(self):
        self.copy(self.cid, self.kim, self.src)
        write_file(os.path.join(self.data, 'kim', 'S020', 'IM1.dcm'), study_uid=self.kim,
                   series_uid='1.2.3.4', series_number=20, series_description='HBP',
                   patient_name='김영희 (new)', patient_id='P1', study_date='20261201')
        self.lib.scan_root(self.src)
        os.remove(self.lib.study_files(self.kim, self.cid)[0])     # and one copy got lost
        res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['old']), (2, 6))
        self.assertEqual(dict(self.studies()[self.kim]['locations'])[self.cid], 8)
        dirs = [n for n in os.listdir(self.lib.root_path(self.cid)) if n != 'collection.json']
        self.assertEqual(len(dirs), 1)                             # not a second folder for the new name

    def test_files_without_extension_get_one(self):
        self.copy(self.cid, self.lee, self.src)
        files = self.lib.study_files(self.lee, self.cid)
        self.assertEqual(len(files), 5)
        self.assertTrue(all(f.endswith('.dcm') for f in files))

    def test_stopping_and_going_on(self):
        n = [0]

        def stop_after_three():
            n[0] += 1
            return n[0] > 4                # one check while planning, then one per file
        res = self.copy(self.cid, self.kim, self.src, is_cancelled=stop_after_three)
        self.assertTrue(res['cancelled'])
        self.assertEqual(res['new'], 3)
        self.assertEqual(dict(self.studies()[self.kim]['locations'])[self.cid], 3)
        res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['old'], res['cancelled']), (4, 3, False))

    def test_a_file_that_cannot_be_read_does_not_stop_the_rest(self):
        victim = self.lib.study_files(self.kim, self.src)[0]
        os.remove(victim)
        res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['failed'], res['error']), (6, 1, None))

    def test_full_disk_and_unwritable_collection(self):
        usage = mock.Mock(free=10)
        with mock.patch.object(hvc.shutil, 'disk_usage', return_value=usage):
            res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['error'], res['new'], res['free']), ('space', 0, 10))
        self.assertGreater(res['need'], 0)
        self.assertEqual(os.listdir(self.lib.root_path(self.cid)), ['collection.json'])

        with mock.patch.object(hvc.os, 'makedirs',
                               side_effect=PermissionError(13, 'denied', '/x/김영희_1')):
            res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual(res['error'], 'denied')                   # no path, no name in it

    def test_a_file_held_by_another_program(self):
        """For a moment: tried again.  For good: the copy stops, and nothing
        half-written stays once it lets go."""
        real, left = os.replace, [2]

        def replace(src, dst):
            if src.endswith('.part') and left[0]:
                left[0] -= 1
                raise PermissionError(13, 'Access is denied')
            real(src, dst)
        folder = self.lib.root_path(self.cid)
        with mock.patch.object(hvc, '_HELD_WAITS', (0.001,) * 3), \
                mock.patch.object(os, 'replace', replace):
            res = self.copy(self.cid, self.kim, self.src)
            self.assertEqual((res['new'], res['error']), (7, None))
            shutil.rmtree(os.path.join(folder, next(os.walk(folder))[1][0]))
            left[0] = 1000
            keep = [3]

            def remove(path, real_remove=os.remove):
                if path.endswith('.part') and keep[0]:
                    keep[0] -= 1
                    raise PermissionError(13, 'Access is denied')
                real_remove(path)
            with mock.patch.object(os, 'remove', remove):
                res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['error']), (0, 'Access is denied'))
        self.assertEqual(keep, [0])
        self.assertFalse(self.parts(folder))

    def parts(self, folder):
        return [n for _d, _s, names in os.walk(folder) for n in names if n.startswith(hvc._PART)]

    def test_leftovers_go_but_not_those_of_another_pc(self):
        self.copy(self.cid, self.kim, self.src)
        folder = self.lib.root_path(self.cid)
        study = os.path.join(folder, next(os.walk(folder))[1][0])
        ours, theirs, old = (hvc.part_name(study, run) for run in (hvc.RUN, 'aaaa', 'bbbb'))
        for path in (ours, theirs, old):
            with open(path, 'wb') as f:
                f.write(b'x')
        os.utime(old, (0, 0))
        self.copy(self.cid, self.kim, self.src)
        self.assertEqual(self.parts(folder), [os.path.basename(theirs)])

    def test_what_was_still_held_goes_later(self):
        """The copy stops, and the program is closed before the file is let go."""
        def refuse(real):
            def act(path, *rest):
                if path.endswith('.part'):
                    raise PermissionError(13, 'Access is denied')
                return real(path, *rest)
            return act
        for cid in (self.cid, self.lib.create_anonymous('anon', self.home, 'HCC')):
            folder = self.lib.root_path(cid)
            with mock.patch.object(hvc, '_HELD_WAITS', (0.001,)), \
                    mock.patch.object(os, 'replace', refuse(os.replace)), \
                    mock.patch.object(os, 'remove', refuse(os.remove)):
                res = self.lib.copy_into(cid, [self.lib.copy_plan(cid, self.kim, self.src)])
                self.assertEqual((res['new'], res['error'], len(res['left'])),
                                 (0, 'Access is denied', 1))
                self.lib.scan_root(cid)
            self.assertEqual(len(self.parts(folder)), 1)
            with mock.patch.object(hvc, 'RUN', 'zzzz'):         # the next run of the program
                self.library('library').scan_root(cid)
            self.assertEqual(self.parts(folder), [])
            self.assertEqual(self.lib.setting(f'parts:{cid}'), '[]')

    def test_scanning_clears_old_leftovers_in_collections_only(self):
        self.copy(self.cid, self.kim, self.src)
        folder = self.lib.root_path(self.cid)
        study = os.path.join(folder, next(os.walk(folder))[1][0])
        for place in (folder, study, self.data):
            for run, age in (('aaaa', 0), ('bbbb', 100000)):
                path = hvc.part_name(place, run)
                with open(path, 'wb') as f:
                    f.write(b'x')
                os.utime(path, (time.time() - age,) * 2)
        self.lib.scan_root(self.cid)
        self.lib.scan_root(self.src)
        self.assertEqual([n[9:13] for n in self.parts(folder)], ['aaaa', 'aaaa'])
        self.assertEqual(len(self.parts(self.data)), 2)         # not ours to touch

    def test_taking_a_study_out(self):
        self.copy(self.cid, self.kim, self.src)
        self.copy(self.cid, self.lee, self.src)
        self.lib.set_comment(self.kim, 'keep')
        self.lib.sync_collection(self.cid)
        out = self.lib.trash_list(self.cid, self.lee)
        self.assertEqual(len(out), 1)
        self.assertTrue(os.path.isdir(out[0]))
        shutil.rmtree(out[0])
        self.lib.forget_copy(self.cid, self.lee)
        self.assertEqual(self.studies()[self.lee]['locations'], [(self.src, 5)])
        self.assertEqual(set(self.manifest(self.cid)['studies']), {self.kim})
        self.assertEqual(len(os.listdir(self.lib.root_path(self.cid))), 2)     # no empty folder left

        # Something else in the study's folder: only the study's own files go.
        top = os.path.join(self.lib.root_path(self.cid), self.manifest(self.cid)['studies'][self.kim]['dir'])
        with open(os.path.join(top, 'report.pdf'), 'w') as f:
            f.write('x')
        out = self.lib.trash_list(self.cid, self.kim)
        self.assertEqual(len(out), 7)
        self.assertTrue(all(p.endswith('.dcm') for p in out))
        for bad in (self.src, 999):                                # never from a registered folder
            with self.assertRaises(ValueError):
                self.lib.trash_list(bad, self.kim)
            with self.assertRaises(ValueError):
                self.lib.forget_copy(bad, self.kim)

    def test_copy_into_a_collection_filled_by_hand(self):
        shutil.copytree(os.path.join(self.data, 'kim'),
                        os.path.join(self.lib.root_path(self.cid), 'by hand', 'kim'))
        self.lib.scan_root(self.cid)
        os.remove(os.path.join(self.lib.root_path(self.cid), 'by hand', 'kim', 'S002', 'IM0001.dcm'))
        res = self.copy(self.cid, self.kim, self.src)
        self.assertEqual((res['new'], res['old']), (1, 6))
        self.assertEqual(len(self.lib.study_files(self.kim, self.cid)), 7)


class NestingTests(CollectionCase):
    def test_a_collection_inside_a_registered_folder_is_indexed_once(self):
        kim, _ = write_study(os.path.join(self.data, 'kim'))
        src = self.folder()
        cid = self.lib.create_collection('set', self.data)
        self.copy(cid, kim, src)
        self.lib.scan_root(src)
        self.assertEqual(sorted(self.studies()[kim]['locations']), sorted([(src, 4), (cid, 4)]))
        self.assertEqual(self.lib.folders_around(self.lib.root_path(cid)), [src])

        # A folder registered around it later leaves the collection alone too.
        self.lib.remove_root(src)
        outer = self.folder(self.tmp)
        self.assertEqual({r['id'] for r in self.lib.roots()}, {outer, cid})
        self.assertEqual(sorted(self.studies()[kim]['locations']), sorted([(outer, 4), (cid, 4)]))

        # Off the list, its files are the folder's again.
        self.lib.remove_root(cid)
        self.lib.scan_root(outer)
        self.assertEqual(self.studies()[kim]['locations'], [(outer, 8)])

        # Back on the list, by adopting it.
        path = os.path.join(self.data, 'set')
        cid, outcome, _ = self.lib.adopt_collection(path)
        self.assertEqual(outcome, 'added')
        self.lib.scan_root(cid)
        self.lib.scan_root(outer)
        self.assertEqual(sorted(self.studies()[kim]['locations']), sorted([(outer, 4), (cid, 4)]))

    def test_what_a_dropped_folder_stands_for(self):
        a = self.lib.root_path(self.lib.create_collection('a', self.home))
        b = self.lib.root_path(self.lib.create_collection('b', self.home))
        self.assertEqual(hvc.collections_in(a), ([a], False))
        self.assertEqual(hvc.collections_in(self.home), ([a, b], False))
        write_study(os.path.join(self.home, 'plain'))
        self.assertEqual(hvc.collections_in(self.home), ([a, b], True))
        self.assertEqual(hvc.collections_in(self.data), ([], True))


class ManifestTests(CollectionCase):
    def setUp(self):
        super().setUp()
        self.kim, _ = write_study(os.path.join(self.data, 'kim'), patient_name='김영희')
        self.src = self.folder()
        self.cid = self.lib.create_collection('set', self.home)
        self.copy(self.cid, self.kim, self.src)
        self.path = self.lib.root_path(self.cid)

    def test_entries_travel_with_the_folder(self):
        self.lib.set_comment(self.kim, '간 S8 2 cm')
        self.lib.set_tags(self.kim, 'HCC, LR-5')
        self.lib.set_flagged([self.kim], True)
        self.lib.mark_opened(self.kim)
        self.assertTrue(self.lib.sync_collection(self.cid))
        entry = self.manifest(self.cid)['studies'][self.kim]
        self.assertEqual((entry['memo'], entry['tags'], entry['flagged'], entry['status']),
                         ('간 S8 2 cm', ['HCC', 'LR-5'], True, 'active'))

        moved = os.path.join(self.tmp, 'other pc', 'set')
        shutil.copytree(self.path, moved)
        other = self.library('other')
        cid, outcome, _ = other.adopt_collection(moved)
        other.scan_root(cid)
        self.assertEqual((outcome, other.roots()[0]['name']), ('added', 'set'))
        row = self.studies(other)[self.kim]
        self.assertEqual((row['comment'], row['tags'], row['flagged'], row['status']),
                         ('간 S8 2 cm', 'HCC, LR-5', True, hv_library.STATUS_ACTIVE))
        self.assertEqual(other.adopt_collection(moved)[1], 'exists')

        # A second library on the same folder: edits of both sides meet.
        other.set_tags(self.kim, 'HCC, LR-5, teaching')
        other.rename_root(cid, 'renamed')
        other.sync_collection(cid)
        shutil.copyfile(os.path.join(moved, 'collection.json'),
                        os.path.join(self.path, 'collection.json'))
        self.lib.set_status([self.kim], hv_library.STATUS_DONE)
        self.lib.scan_root(self.cid)
        row = self.studies()[self.kim]
        self.assertEqual((row['tags'], row['status']),
                         ('HCC, LR-5, teaching', hv_library.STATUS_DONE))
        self.assertIn('renamed', {r['name'] for r in self.lib.roots()})
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['status'], 'done')

    def edit_elsewhere(self, change):
        """Take the folder to another PC, `change` it there, and bring its
        collection.json back."""
        moved = os.path.join(self.tmp, 'other pc', 'set')
        shutil.rmtree(moved, ignore_errors=True)
        shutil.copytree(self.path, moved)
        other = self.library('other')
        cid, _o, _d = other.adopt_collection(moved)
        other.scan_root(cid)
        change(other)
        self.assertTrue(other.sync_collection(cid))
        shutil.copyfile(os.path.join(moved, 'collection.json'),
                        os.path.join(self.path, 'collection.json'))

    def entry(self):
        row = self.studies()[self.kim]
        return row['comment'], row['tags'], row['flagged'], row['status']

    def test_what_was_changed_elsewhere_replaces_what_is_here(self):
        self.lib.set_comment(self.kim, 'S8, 2 cm')
        self.lib.set_tags(self.kim, 'HCC, check')
        self.lib.set_flagged([self.kim], True)
        self.lib.set_status([self.kim], hv_library.STATUS_DONE)
        self.lib.sync_collection(self.cid)

        def change(other):
            other.set_comment(self.kim, 'S7, 3 cm')
            other.set_tags(self.kim, 'HCC')
            other.set_flagged([self.kim], False)
            other.set_status([self.kim], hv_library.STATUS_ACTIVE)
        self.edit_elsewhere(change)
        self.lib.scan_root(self.cid)
        self.assertEqual(self.entry(), ('S7, 3 cm', 'HCC', False, hv_library.STATUS_ACTIVE))
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'], 'S7, 3 cm')
        self.edit_elsewhere(lambda other: other.set_comment(self.kim, ''))
        self.lib.scan_root(self.cid)
        self.assertEqual(self.entry()[0], '')

    def test_memos_changed_on_both_sides_are_both_kept(self):
        self.lib.set_comment(self.kim, 'S8')
        self.lib.set_tags(self.kim, 'a, b, c')
        self.lib.sync_collection(self.cid)

        def change(other):
            other.set_comment(self.kim, 'S8, washout')
            other.set_tags(self.kim, 'a, c, there')
        self.edit_elsewhere(change)
        self.lib.set_comment(self.kim, 'S8, capsule')
        self.lib.set_tags(self.kim, 'a, b, here')
        self.lib.rename_root(self.cid, 'renamed here')
        self.lib.scan_root(self.cid)
        both = ('S8, capsule\nS8, washout', 'a, here, there')
        self.assertEqual(self.entry()[:2], both)
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'], both[0])
        self.assertEqual(self.manifest(self.cid)['name'], 'renamed here')
        self.lib.scan_root(self.cid)
        self.assertEqual(self.entry()[:2], both)                # and not once more

        # Nor is a memo lost to a collection that was never listed here.
        self.edit_elsewhere(lambda other: other.set_comment(self.kim, 'from there'))
        self.lib.remove_root(self.cid)
        self.lib.set_comment(self.kim, 'from here')
        self.cid = self.lib.adopt_collection(self.path)[0]
        self.lib.scan_root(self.cid)
        self.assertEqual(self.entry()[0], 'from here\nfrom there')

    def test_a_lost_file_does_not_empty_the_memos(self):
        self.lib.set_comment(self.kim, 'memo')
        self.lib.sync_collection(self.cid)
        os.remove(os.path.join(self.path, 'collection.json'))
        lee, _ = write_study(os.path.join(self.data, 'lee'), patient_name='이철수')
        self.lib.scan_root(self.src)
        os.remove(self.lib.study_files(self.kim, self.cid)[0])
        for uid in (self.kim, lee):                             # writes a new one first
            self.assertGreater(self.copy(self.cid, uid, self.src)['new'], 0)
        self.assertEqual(self.entry()[0], 'memo')
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'], 'memo')

    def test_what_was_removed_here_does_not_come_back(self):
        self.lib.set_tags(self.kim, 'a, b')
        self.lib.sync_collection(self.cid)
        self.lib.set_tags(self.kim, 'a')
        self.lib.set_comment(self.kim, '')
        self.lib.scan_root(self.cid)                   # before the file was brought up to date
        self.assertEqual(self.studies()[self.kim]['tags'], 'a')
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['tags'], ['a'])

        # Nor from a file that cannot be written (a CD, a locked USB stick).
        other = self.library('other')
        other.set_flagged([self.kim], True)            # so there is something to write at once
        cid, _o, _d = other.adopt_collection(self.path)
        with mock.patch.object(hvc, 'save_manifest', side_effect=PermissionError(13, 'denied')):
            other.scan_root(cid)
            self.assertEqual(self.studies(other)[self.kim]['tags'], 'a')
            other.set_tags(self.kim, '')
            self.assertFalse(other.sync_collection(cid))
            other.scan_root(cid)
            self.assertEqual(self.studies(other)[self.kim]['tags'], '')

    def test_the_file_is_written_only_when_something_changed(self):
        path = os.path.join(self.path, 'collection.json')
        os.utime(path, (1, 1))
        self.lib.scan_root(self.cid)
        self.lib.sync_collection(self.cid)
        self.assertEqual(os.stat(path).st_mtime, 1)

    def test_damaged_and_missing_files_are_replaced_without_loss(self):
        self.lib.set_comment(self.kim, 'memo')
        self.lib.sync_collection(self.cid)
        path = os.path.join(self.path, 'collection.json')
        with open(path, 'w') as f:
            f.write('{"format": "hwangviewer-coll')
        self.lib.scan_root(self.cid)
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'], 'memo')
        self.assertEqual(self.manifest(self.cid)['name'], 'set')
        self.assertEqual(len([n for n in os.listdir(self.path) if '.damaged-' in n]), 1)
        os.remove(path)
        self.lib.scan_root(self.cid)
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'], 'memo')

        self.assertFalse(hvc.is_collection(self.data))
        with open(os.path.join(self.data, 'collection.json'), 'w') as f:
            f.write('{"cards": []}')                              # somebody else's collection.json
        self.assertFalse(hvc.is_collection(self.data))

    def test_what_this_version_does_not_know_is_kept(self):
        man = self.manifest(self.cid)
        man['fields'] = {'x': 1}
        man['studies'][self.kim]['diagnosis'] = 'HCC'
        with open(os.path.join(self.path, 'collection.json'), 'w', encoding='utf-8') as f:
            json.dump(man, f)
        self.lib.set_comment(self.kim, 'later')
        self.lib.scan_root(self.cid)
        man = self.manifest(self.cid)
        self.assertEqual((man['fields'], man['studies'][self.kim]['diagnosis'],
                          man['studies'][self.kim]['memo']), ({'x': 1}, 'HCC', 'later'))

    def test_a_folder_name_in_the_file_cannot_point_outside(self):
        for bad in ('../../data/kim', '..', 'C:x', '/etc', 7, None):
            self.assertEqual(hvc.entry_dir({'dir': bad}), '')
        man = self.manifest(self.cid)
        man['studies'][self.kim]['dir'] = '../outside'
        with open(os.path.join(self.path, 'collection.json'), 'w', encoding='utf-8') as f:
            json.dump(man, f)
        self.assertNotIn('..', self.lib.copy_plan(self.cid, self.kim, self.src)['dir'])

    def test_unplugged_collection_is_kept_and_catches_up(self):
        away = self.path + '.away'
        os.rename(self.path, away)
        self.assertTrue(self.lib.scan_root(self.cid)['offline'])
        self.lib.set_comment(self.kim, 'typed while it was away')
        self.assertFalse(self.lib.sync_collection(self.cid))
        self.assertFalse(os.path.exists(self.path))
        os.rename(away, self.path)
        self.lib.scan_root(self.cid)
        self.assertEqual(self.manifest(self.cid)['studies'][self.kim]['memo'],
                         'typed while it was away')

    def test_rebuild_wipe_export_and_import(self):
        self.lib.set_comment(self.kim, 'memo')
        self.lib.clear_index()
        for rid in (self.src, self.cid):
            self.lib.scan_root(rid)
        self.assertEqual(len(self.studies()[self.kim]['locations']), 2)

        out = self.lib.export_to(os.path.join(self.tmp, 'usb', 'HwangViewer-library.db'))
        other = self.library('other')
        other.import_from(out)
        kinds = {r['kind'] for r in other.roots()}
        self.assertEqual(kinds, {'folder', 'collection'})
        self.assertEqual(len(self.studies(other)[self.kim]['locations']), 2)

        self.lib.wipe()
        self.assertEqual(self.lib.setting(f"manifest:{self.cid}"), '')
        self.assertEqual(self.lib.setting(f"entries:{self.cid}"), '')        # holds memos
        self.assertTrue(os.path.isfile(os.path.join(self.path, 'collection.json')))


class NoUidTests(CollectionCase):
    def write_case(self, folder, n=3, study_uid=None, **tags):
        for k in range(1, n + 1):
            write_file(os.path.join(folder, f"IM{k}.dcm"), study_uid=study_uid, series_uid=None,
                       instance_number=k, **tags)

    def only(self, lib=None):
        rows = (lib or self.lib).studies()
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_memo_follows_a_moved_folder(self):
        self.write_case(os.path.join(self.data, 'case 1'))
        rid = self.folder()
        self.lib.set_comment(self.only()['study_uid'], 'memo')
        self.lib.remove_root(rid)
        moved = os.path.join(self.tmp, 'elsewhere')
        os.rename(self.data, moved)
        rid = self.folder(moved)
        self.assertEqual(self.only()['comment'], 'memo')
        # Renamed inside the registered folder, and after a rebuild.
        os.rename(os.path.join(moved, 'case 1'), os.path.join(moved, 'HCC 1'))
        self.lib.scan_root(rid)
        self.assertEqual(self.only()['comment'], 'memo')
        self.lib.clear_index()
        self.lib.scan_root(rid)
        self.assertEqual(self.only()['comment'], 'memo')

    def test_files_added_later_join_the_study(self):
        self.write_case(os.path.join(self.data, 'case'))
        rid = self.folder()
        uid = self.only()['study_uid']
        write_file(os.path.join(self.data, 'case', 'IM0.dcm'), study_uid=None, series_uid=None)
        self.lib.scan_root(rid)
        self.assertEqual((self.only()['study_uid'], self.only()['n_series'],
                          self.only()['n_images']), (uid, 1, 4))

    def test_different_cases_are_never_one_study(self):
        # Stripped data: the first slice is blank and the same in both cases.
        blank = os.path.join(self.tmp, 'blank.dcm')
        write_file(blank, study_uid=None, series_uid=None, patient_id='')
        for case in ('a', 'b'):
            folder = os.path.join(self.data, case, 'dicom')
            self.write_case(folder, patient_id='')
            shutil.copyfile(blank, os.path.join(folder, 'IM0.dcm'))
        # And one patient's folder twice: two rows, as before, not one with doubled images.
        shutil.copytree(os.path.join(self.data, 'a'), os.path.join(self.data, 'a copy'))
        self.folder()
        rows = self.lib.studies()
        self.assertEqual([r['n_images'] for r in rows], [4, 4, 4])
        self.assertEqual(len({r['study_uid'] for r in rows}), 3)

    def test_nor_are_cases_in_different_registered_folders(self):
        blank = os.path.join(self.tmp, 'blank.dcm')
        write_file(blank, study_uid=None, series_uid=None, patient_id='')
        for root in ('one', 'two'):
            self.write_case(os.path.join(self.tmp, root, 'dicom'), patient_id='')
            shutil.copyfile(blank, os.path.join(self.tmp, root, 'dicom', 'IM0.dcm'))
            self.folder(os.path.join(self.tmp, root))
        self.assertEqual([r['n_images'] for r in self.lib.studies()], [4, 4])
        # The same folder in two places is one study in two places.
        shutil.copytree(os.path.join(self.tmp, 'one'), os.path.join(self.tmp, 'one again'))
        self.folder(os.path.join(self.tmp, 'one again'))
        self.assertEqual(sorted(len(r['locations']) for r in self.lib.studies()), [1, 2])

    def test_two_patients_in_one_folder_without_series_uids(self):
        for k, (uid, pid) in enumerate((('1.2.1', 'A'), ('1.2.2', 'B'))):
            write_file(os.path.join(self.data, 'mix', f'IM{k}.dcm'), study_uid=uid,
                       series_uid=None, patient_id=pid)
        self.folder()
        self.assertEqual({(r['study_uid'], r['n_images']) for r in self.lib.studies()},
                         {('1.2.1', 1), ('1.2.2', 1)})

    def test_a_copy_is_the_same_study_wherever_it_goes(self):
        self.write_case(os.path.join(self.data, 'case 1'), patient_name='A')
        # Series UIDs but no study UID: several series folders in the copy.
        for k in (1, 2, 3, 4):
            write_file(os.path.join(self.data, 'case 2', f'IM{k}.dcm'), study_uid=None,
                       series_uid=f'1.2.{k % 2}', series_number=k % 2, instance_number=k,
                       patient_name='B', patient_id='P2')
        src = self.folder()
        cid = self.lib.create_collection('set', self.home)
        uids = set(self.studies())
        self.assertEqual(len(uids), 2)
        for uid in uids:
            self.lib.set_comment(uid, 'memo of ' + self.studies()[uid]['patient_name'])
            self.assertEqual(self.copy(cid, uid, src)['new'], self.studies()[uid]['n_images'])
            self.assertEqual(self.copy(cid, uid, src)['new'], 0)
        self.assertEqual(set(self.studies()), uids)
        self.assertTrue(all(len(r['locations']) == 2 for r in self.lib.studies()))
        self.lib.clear_index()
        for rid in (cid, src):
            self.lib.scan_root(rid)
        self.assertEqual(set(self.studies()), uids)

        moved = os.path.join(self.tmp, 'other pc', 'set')
        shutil.copytree(self.lib.root_path(cid), moved)
        other = self.library('other')
        other.scan_root(other.adopt_collection(moved)[0])
        self.assertEqual({r['patient_name']: (r['study_uid'] in uids, r['comment'], r['n_series'])
                          for r in other.studies()},
                         {'A': (True, 'memo of A', 1), 'B': (True, 'memo of B', 2)})

    def test_entries_made_with_v4_3_are_carried_over(self):
        folder = os.path.join(self.data, 'case')
        self.write_case(folder, patient_id='P9')
        rid = self.folder()
        old_study = 'x-study-' + hashlib.sha1(f"{folder}|P9".encode()).hexdigest()[:24]
        old_series = 'x-series-' + hashlib.sha1(folder.encode()).hexdigest()[:24]

        def as_v43():
            new = self.only()['study_uid']
            self.assertTrue(new.startswith('x2-study-'))
            conn = self.lib._conn()
            with conn:
                conn.execute("UPDATE study SET study_uid=?", (old_study,))
                conn.execute("UPDATE series SET study_uid=?, series_uid=?", (old_study, old_series))
                conn.execute("UPDATE file SET series_uid=?", (old_series,))
                conn.execute("UPDATE study_root SET study_uid=?", (old_study,))
                conn.execute("UPDATE study_user SET study_uid=?", (old_study,))
            return new

        self.lib.set_comment(self.only()['study_uid'], 'memo')
        new = as_v43()
        res = self.lib.scan_root(rid)
        self.assertEqual((res['read'], res['added']), (3, 0))
        self.assertEqual((self.only()['study_uid'], self.only()['comment']), (new, 'memo'))
        self.assertEqual(self.lib.scan_root(rid)['read'], 0)      # once only

        as_v43()                                                   # an index rebuilt by this version
        self.lib.clear_index()
        self.lib.scan_root(rid)
        self.assertEqual(self.only()['comment'], 'memo')

        as_v43()                                                   # its folder moved in the meantime
        moved = os.path.join(self.tmp, 'moved')
        os.rename(self.data, moved)
        conn = self.lib._conn()
        with conn:
            conn.execute("UPDATE root SET path=?", (moved,))
        self.lib.scan_root(rid)
        self.assertEqual(self.only()['comment'], 'memo')


if __name__ == '__main__':
    unittest.main()
