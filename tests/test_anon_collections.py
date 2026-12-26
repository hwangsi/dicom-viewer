"""Collections of de-identified copies in the library: python -m unittest discover -s tests"""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from unittest import mock

import pydicom
from pydicom.uid import generate_uid

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hv_anonymize as hva                                         # noqa: E402
import hv_collection as hvc                                        # noqa: E402
from hv_library import Library, NoLinkingKey, anon_prefix, _same_patient   # noqa: E402
from make_dicom import region, write_file, write_study, write_us    # noqa: E402


def read(path):
    with open(path, 'rb') as f:
        return f.read()


@contextlib.contextmanager
def held(times):
    """Every file just written is open in another program for a while: moving
    it is refused `times` times, as Windows does."""
    real, tries = os.replace, {}

    def replace(src, dst):
        tries[src, len(tries)] = 1
        if sum(s == src for s, _n in tries) <= times:
            raise PermissionError(13, 'Access is denied')
        real(src, dst)
    with mock.patch.object(os, 'replace', replace), \
            mock.patch.object(hvc, '_HELD_WAITS', (0.001,) * 3):
        yield tries


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='hv-anoncol-')
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.src = os.path.join(self.dir, 'src')
        self.home = os.path.join(self.dir, 'Collections')
        self.lib = self.library('library.db')

    def library(self, name):
        lib = Library(os.path.join(self.dir, name))
        self.addCleanup(lib.close)
        return lib

    def study(self, folder, name='HONG^GILDONG', pid='12345678', birth='19700315', **tags):
        return write_study(os.path.join(self.src, folder), patient_name=name, patient_id=pid,
                           birth_date=birth, **{'series': ((1, 'Axial', 3), (2, 'HBP', 2)), **tags})[0]

    def scan(self, lib=None):
        lib = lib or self.lib
        rid = lib.add_root(self.src)[0]
        lib.scan_root(rid)
        return rid

    def add(self, col, uids, src, lib=None, **kw):
        lib = lib or self.lib
        res = lib.copy_into(col, [lib.copy_plan(col, u, src) for u in uids], **kw)
        lib.scan_root(col)
        lib.sync_collection(col)
        return res

    def rows(self, col, lib=None):
        lib = lib or self.lib
        return sorted((r for r in lib.studies() if any(x == col for x, _n in r['locations'])),
                      key=lambda r: (r['patient_id'], r['study_date']))

    def files(self, folder):
        return sorted(os.path.relpath(os.path.join(d, n), folder)
                      for d, _s, names in os.walk(folder) for n in names)


class Copying(Case):
    def test_studies_become_numbered_patients(self):
        a1 = self.study('a1', study_date='20260110')
        a2 = self.study('a2', study_date='20260210')
        b = self.study('b', name='KIM^YOUNGHEE', pid='87654321', birth='19800101')
        src = self.scan()
        before = {p: read(os.path.join(self.src, p)) for p in self.files(self.src)}
        col = self.lib.create_anonymous('HCC', self.home, 'hcc')
        res = self.add(col, [a1, a2, b], src)
        self.assertEqual((res['new'], res['failed'], res['skipped']), (15, 0, []))
        rows = self.rows(col)
        self.assertEqual([r['patient_id'] for r in rows], ['HCC-001', 'HCC-001', 'HCC-002'])
        self.assertEqual({r['patient_name'] for r in rows}, {'HCC-001', 'HCC-002'})
        self.assertEqual([r['n_images'] for r in rows], [5, 5, 5])
        # a patient's studies stay as far apart as they were
        days = [hva.date(int(d[:4]), int(d[4:6]), int(d[6:])) for d in
                (rows[0]['study_date'], rows[1]['study_date'])]
        self.assertEqual((days[1] - days[0]).days, 31)
        for row, original in zip(rows, ('20260110', '20260210', '20261201')):
            self.assertLess(row['study_date'], str(int(original) - 10000))     # over a year back
        # the originals are as they were, and nothing in the folder names anyone
        self.assertEqual(before, {p: read(os.path.join(self.src, p))
                                  for p in self.files(self.src)})
        folder = self.lib.root_path(col)
        text = read(os.path.join(folder, hvc.MANIFEST)).decode('utf-8')
        for needle in ('HONG', 'KIM', '12345678', '87654321', a1, a2, b, '20260110'):
            self.assertNotIn(needle, text)
            self.assertFalse([p for p in self.files(folder) if needle in p], needle)
        secret = self.lib._conn().execute("SELECT secret FROM anon_set").fetchone()[0]
        self.assertNotIn(secret, text)

    def test_adding_later_keeps_the_number_and_adds_nothing_twice(self):
        a1 = self.study('a1')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        self.add(col, [a1], src)
        folder = self.lib.root_path(col)
        before = self.files(folder)
        res = self.add(col, [a1], src)
        self.assertEqual((res['new'], res['old']), (0, 5))
        self.assertEqual(self.files(folder), before)
        b = self.study('b', name='KIM', pid='2222', birth='19800101')
        a2 = self.study('a2', study_date='20260501')
        self.lib.scan_root(src)
        self.add(col, [b, a2], src)
        self.assertEqual([r['patient_id'] for r in self.rows(col)], ['HCC-001', 'HCC-001', 'HCC-002'])
        # one image deleted by hand comes back, alone
        gone = next(p for p in self.files(folder) if p.endswith('.dcm'))
        os.remove(os.path.join(folder, gone))
        self.lib.scan_root(col)
        res = self.add(col, [a1, b, a2], src)
        self.assertEqual((res['new'], res['old']), (1, 14))

    def test_dates_removed(self):
        a = self.study('a')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC', hva.REMOVE)
        self.add(col, [a], src)
        (row,) = self.rows(col)
        self.assertEqual((row['study_date'], row['study_time']), ('', ''))
        (line,) = self.lib.linking_table(col)
        self.assertEqual((line[0], line[1], line[4], line[5]), ('HCC-001', '12345678', '20261201', ''))

    def test_what_is_left_out_is_reported(self):
        a = self.study('a')
        ultrasound = self.study('us', modality='US', series=((1, 'Liver', 2),),
                                name='LEE', pid='333', birth='19900101')
        c = self.study('c', name='PARK', pid='4444', birth='19910101')
        path = os.path.join(self.src, 'a', 'dose.dcm')
        write_file(path, study_uid=a, series_uid='1.2.3.999', patient_name='HONG^GILDONG',
                   patient_id='12345678', series_number=99, series_description='Dose Report')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        res = self.add(col, [a, ultrasound, c], src)
        self.assertEqual(res['new'], 10)
        self.assertEqual([(p['source_uid'], p['labels'][s], why, n) for p, s, why, n in res['skipped']],
                         [(a, (99, 'Dose Report'), 'capture', 1), (ultrasound, (1, 'Liver'), 'kind', 2)])
        # nothing is left of the study none of whose images could be copied
        self.assertEqual([r['patient_id'] for r in self.rows(col)], ['HCC-001', 'HCC-002'])
        folder = self.lib.root_path(col)
        self.assertEqual(len([n for n in os.listdir(folder) if n != hvc.MANIFEST]), 2)
        self.assertEqual(len(hvc.load_manifest(folder)[0]['studies']), 2)
        self.assertEqual([r[0] for r in self.lib.linking_table(col)], ['HCC-001', 'HCC-002'])

    def test_in_worker_processes(self):
        a = self.study('a', series=((1, 'Axial', 70),), size=16)
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        seen = []
        with ProcessPoolExecutor(2) as ex:
            res = self.add(col, [a], src, get_executor=lambda: ex,
                           progress=lambda done, total: seen.append((done, total)))
        self.assertEqual((res['new'], res['failed'], res['error']), (70, 0, None))
        self.assertEqual(seen[0], (0, 70))
        self.assertEqual(seen[-1], (70, 70))
        self.assertEqual(self.rows(col)[0]['n_images'], 70)

    def screens(self, folder, *images, name='CHOI', pid='555', study=None, series=None):
        """An ultrasound study: images are arguments for write_us -> its UID."""
        study, series = study or generate_uid(), series or generate_uid()
        for k, how in enumerate(images, 1):
            write_us(os.path.join(self.src, folder, f'{k}.dcm'), study_uid=study, series_uid=series,
                     instance_number=k, patient_name=name, patient_id=pid, birth_date='19800101',
                     **{'regions': [region(20, 30, 139, 99)], **how})
        return study

    def reviewed(self, col, uid, src, res, take=lambda k: True):
        """The second time round, as the review screen has it done."""
        plan = self.lib.copy_plan(col, uid, src)
        looks = {r['file']['path']: {'keep': r['keep'], 'stamp': r['stamp'], 'black': ()}
                 for k, r in enumerate(res['review']) if take(k) and r['plan']['source_uid'] == uid}
        plan['files'] = [f for f in plan['files'] if f['path'] in looks]
        plan['reviewed'] = looks
        return plan

    def test_ultrasound_goes_in_after_somebody_has_looked_at_it(self):
        us = self.screens('us', {}, dict(frames=3), dict(regions=[]), {})
        ct = self.study('ct')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        res = self.add(col, [us, ct], src)
        self.assertEqual((res['new'], len(res['review'])), (5, 3))
        self.assertEqual([(why, n) for _p, _s, why, n in res['skipped']], [('regions', 1)])
        self.assertEqual([r['file']['path'][-5:] for r in res['review']], ['1.dcm', '2.dcm', '4.dcm'])
        self.assertEqual([r['frames'] for r in res['review']], [1, 3, 1])
        # Until then the number belongs to nobody.
        self.assertEqual(self.numbers(col), {'HCC-001': 5})
        with ProcessPoolExecutor(2) as pool:
            again = self.lib.copy_into(col, [self.reviewed(col, us, src, res, lambda k: k != 2)],
                                       get_executor=lambda: pool)
        self.assertEqual((again['new'], again['failed'], again['review'], again['skipped']), (2, 0, [], []))
        self.assertEqual(self.numbers(col), {'HCC-001': 5, 'HCC-002': 2})
        self.lib.scan_root(col)
        self.assertEqual([r['patient_id'] for r in self.rows(col)], ['HCC-001', 'HCC-002'])
        third = self.add(col, [us], src)                     # those that are in are not asked about again
        self.assertEqual((third['old'], [r['file']['path'][-5:] for r in third['review']]), (2, ['4.dcm']))
        self.assertEqual(self.numbers(col), {'HCC-001': 5, 'HCC-002': 2})

    def test_stopped_during_the_last_batch(self):
        """All files were looked at then, but nobody wants to go on with them."""
        for n in (2, 8, 9):
            with self.subTest(n):
                us = self.screens(f'us{n}', *[{}] * n)
                src = self.scan()
                col = self.lib.create_anonymous(f'HCC{n}', self.home, 'HCC')
                looked, real = [], hva._one_file

                def one(*args):
                    looked.append(1)
                    return real(*args)
                with mock.patch.object(hva, '_one_file', one):
                    res = self.add(col, [us], src, is_cancelled=lambda: bool(looked))
                self.assertEqual((res['cancelled'], res['new'], res['error']), (True, 0, None))
        ct = self.study('ct')                                # all of it went in: nothing was stopped
        src, done = self.scan(), []
        res = self.add(self.lib.create_anonymous('CT', self.home, 'CT'), [ct], src,
                       progress=lambda n, _t: done.append(n), is_cancelled=lambda: bool(done and done[-1]))
        self.assertEqual((res['cancelled'], res['new']), (False, 5))

    def test_a_long_clip_can_be_stopped(self):
        us = self.screens('us', dict(frames=40))
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.reviewed(col, us, src, self.add(col, [us], src))
        frames, told, real, work = [], [], hva.erased_frame, hva.anonymize_files

        def noted(job, items):
            told.append(job['stop'])
            return work(job, items)

        def slow(args, *rest):
            frames.append(args[1])
            end = time.time() + 10
            while len(frames) == 3 and not os.path.exists(told[0]) and time.time() < end:
                time.sleep(0.01)
            return real(args, *rest)
        with ThreadPoolExecutor(1) as pool, mock.patch.object(hva, 'erased_frame', slow), \
                mock.patch.object(hva, 'anonymize_files', noted):
            asked = mock.Mock(return_value=pool)
            res = self.lib.copy_into(col, [plan], lambda: len(frames) >= 3, None, asked, None)
        self.assertEqual((res['cancelled'], res['new'], res['failed'], res['error']), (True, 0, 0, None))
        self.assertEqual(len(frames), 3)
        self.assertFalse(os.path.exists(os.path.dirname(told[0])))
        self.assertNotIn('watch-workers', [t.name for t in threading.enumerate()])
        self.assertEqual([n for _d, _s, names in os.walk(self.lib.root_path(col)) for n in names],
                         ['collection.json'])
        # The number stays: what was begun might be there after all.
        self.assertEqual(self.add(col, [self.study('ct', name='KIM', pid='9')], self.scan())['new'], 5)
        self.assertEqual(self.numbers(col), {'HCC-002': 5})

    def test_workers_are_not_sent_home_during_a_long_clip(self):
        us = self.screens('us', {})
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.reviewed(col, us, src, self.add(col, [us], src))
        real = hva.anonymize_files
        with ThreadPoolExecutor(1) as pool:
            asked = mock.Mock(return_value=pool)

            def slow(job, items):
                before, end = asked.call_count, time.time() + 10
                while asked.call_count < before + 2 and time.time() < end:
                    time.sleep(0.01)
                self.assertLess(time.time(), end)
                return real(job, items)
            with mock.patch.object(hva, 'anonymize_files', slow):
                self.assertEqual(self.lib.copy_into(col, [plan], get_executor=asked)['new'], 1)

    def test_a_clip_has_a_worker_to_itself(self):
        us = self.screens('us', *[{}] * 10)
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        res = self.add(col, [us], src)
        sizes, real = [], hva.anonymize_files

        def counted(job, items):
            sizes.append(len(items))
            return real(job, items)
        with ThreadPoolExecutor(2) as pool, mock.patch.object(hva, 'anonymize_files', counted):
            asked = mock.Mock(return_value=pool)
            again = self.lib.copy_into(col, [self.reviewed(col, us, src, res)], get_executor=asked)
        self.assertEqual((again['new'], sizes), (10, [1] * 10))
        self.assertTrue(asked.called)                        # few files, but not in this process

    def test_stopped_and_taken_up_again(self):
        a = self.study('a', series=((1, 'Axial', 20),), size=16)
        b = self.study('b', name='KIM', pid='2222')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        done = [0]
        res = self.add(col, [a, b], src, progress=lambda n, _t: done.__setitem__(0, n),
                       is_cancelled=lambda: done[0] >= 8)
        self.assertTrue(res['cancelled'])
        self.assertEqual(res['new'], 8)
        res = self.add(col, [a, b], src)
        self.assertEqual((res['new'], res['old']), (17, 8))
        self.assertEqual([r['patient_id'] for r in self.rows(col)], ['HCC-001', 'HCC-002'])

    def test_an_error_of_the_disk_stops_the_copy(self):
        a = self.study('a')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        with mock.patch.object(hva, '_one_file', side_effect=OSError(28, 'No space left')):
            res = self.add(col, [a], src)
        self.assertEqual((res['error'], res['new']), ('space', 0))
        self.assertEqual(self.files(self.lib.root_path(col)), [hvc.MANIFEST])
        self.assertEqual(self.lib.linking_table(col), [])
        res = self.add(col, [a], src)
        self.assertEqual((res['new'], [r['patient_id'] for r in self.rows(col)]), (5, ['HCC-001']))

    def numbers(self, col):
        """{patient number in the files: how many}; no folder may hold two."""
        folder, out = self.lib.root_path(col), {}
        for d in next(os.walk(folder))[1]:
            files = [p for p in self.files(os.path.join(folder, d)) if p.endswith('.dcm')]
            ids = {pydicom.dcmread(os.path.join(folder, d, p)).PatientID for p in files}
            self.assertEqual(len(ids), 1, ids)
            number = ids.pop()
            self.assertTrue(d.startswith(number), d)
            out[number] = out.get(number, 0) + len(files)
        return out

    def ended_early(self, trouble):
        """A copy that ends while workers are still writing, after nothing but
        images that are left out; then another patient, then the first again."""
        a = self.study('a', series=((1, 'Axial', 72),))
        b = self.study('b', name='KIM', pid='2222', birth='19800101')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.lib.copy_plan(col, a, src)
        order = {f['path']: n for n, f in enumerate(plan['files'])}
        real, done = hva._one_file, [0]

        def one_file(path, *rest):
            n = order.get(path, 0)
            if path in order and n < 8:
                return 'capture'
            if n >= 8:
                time.sleep(0.01)
                if trouble and n == 8:
                    raise OSError(28, 'No space left')
            return real(path, *rest)
        with ThreadPoolExecutor(6) as pool, mock.patch.object(hva, '_one_file', one_file):
            res = self.lib.copy_into(col, [plan], progress=lambda n, _t: done.__setitem__(0, n),
                                     is_cancelled=lambda: not trouble and done[0] >= 8,
                                     get_executor=lambda: pool)
            there = self.files(self.lib.root_path(col))
            time.sleep(0.2)
            self.assertEqual(self.files(self.lib.root_path(col)), there)      # it is over
        self.assertEqual(len(there) - 1, res['new'])
        self.assertGreater(res['new'], 0)
        self.assertEqual(done[0], res['new'] + 8)
        self.add(col, [b], src)
        self.add(col, [a], src)
        self.assertEqual(self.numbers(col), {'HCC-001': 72, 'HCC-002': 5})
        self.assertEqual([r[:2] for r in self.lib.linking_table(col)],
                         [('HCC-001', '12345678'), ('HCC-002', '2222')])
        return res

    def test_stopping_waits_for_what_the_workers_have_begun(self):
        self.assertTrue(self.ended_early(trouble=False)['cancelled'])

    def test_so_does_an_error_of_the_disk(self):
        self.assertEqual(self.ended_early(trouble=True)['error'], 'space')

    def test_a_stopped_study_keeps_its_number(self):
        """Also when nothing of it was copied: the number is given back only
        when all its files were looked at."""
        a = self.study('a')
        b = self.study('b', name='KIM', pid='2222', birth='19800101')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        calls = []
        with mock.patch.object(hva, '_one_file', side_effect=AssertionError):
            res = self.add(col, [a], src, is_cancelled=lambda: calls.append(1) or len(calls) > 2)
        self.assertEqual((res['cancelled'], res['new']), (True, 0))
        self.assertEqual(self.files(self.lib.root_path(col)), [hvc.MANIFEST])
        self.add(col, [b], src)
        self.add(col, [a], src)
        self.assertEqual([(r[0], r[1]) for r in self.lib.linking_table(col)],
                         [('HCC-001', '12345678'), ('HCC-002', '2222')])

    def test_workers_that_die(self):
        """What was done is counted once, the rest is done without them."""
        a = self.study('a', series=((1, 'Axial', 72),))
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        asked = []

        class Pool(ThreadPoolExecutor):
            def submit(self, *args):
                asked.append(1)
                if len(asked) > 5:
                    raise RuntimeError('cannot schedule new futures after shutdown')
                return super().submit(*args)
        with Pool(4) as pool:
            res = self.add(col, [a], src, get_executor=lambda: pool)
        self.assertEqual(len(asked), 6)
        self.assertEqual((res['new'], res['old'], res['failed'], res['cancelled']), (72, 0, 0, False))
        self.assertEqual(self.numbers(col), {'HCC-001': 72})

    def test_a_caller_that_fails_leaves_nothing_running(self):
        a = self.study('a', series=((1, 'Axial', 72),))
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.lib.copy_plan(col, a, src)

        def progress(done, _total):
            if done:
                raise ZeroDivisionError
        real = hva._one_file
        with ThreadPoolExecutor(6) as pool, mock.patch.object(
                hva, '_one_file', lambda *args: time.sleep(0.01) or real(*args)):
            with self.assertRaises(ZeroDivisionError):
                self.lib.copy_into(col, [plan], progress=progress, get_executor=lambda: pool)
            there = self.files(self.lib.root_path(col))
            time.sleep(0.2)
            self.assertEqual(self.files(self.lib.root_path(col)), there)

    def test_a_file_held_by_another_program(self):
        a = self.study('a')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        with held(2) as tries:
            res = self.add(col, [a], src)
        self.assertEqual((res['new'], res['failed'], res['error']), (5, 0, None))
        self.assertGreater(len(tries), 10)
        parts = {os.path.basename(src) for src, _n in tries if src.endswith('.part')}
        # by their names they are known as ours, whoever wrote them
        self.assertTrue(parts and all(n.startswith(hvc._PART + hvc.RUN) for n in parts), parts)
        self.assertFalse([p for p in self.files(self.lib.root_path(col)) if hvc._PART in p])

    def test_a_file_that_is_not_let_go(self):
        """The copy stops; what is half-written goes as soon as it can."""
        a = self.study('a')
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.lib.copy_plan(col, a, src)
        real_replace, real_remove, keep = os.replace, os.remove, [2]

        def replace(src, dst):
            if src.endswith('.part'):
                raise PermissionError(13, 'Access is denied')
            real_replace(src, dst)

        def remove(path):
            if path.endswith('.part') and keep[0]:
                keep[0] -= 1
                raise PermissionError(13, 'Access is denied')
            real_remove(path)
        with mock.patch.object(os, 'replace', replace), mock.patch.object(os, 'remove', remove), \
                mock.patch.object(hvc, '_HELD_WAITS', (0.001,) * 3):
            res = self.lib.copy_into(col, [plan])
        self.assertEqual((res['new'], res['error'], keep), (0, 'Access is denied', [0]))
        self.assertEqual(self.files(self.lib.root_path(col)), [hvc.MANIFEST])

    def test_reasons_are_told_by_series(self):
        a = self.study('a', series=((1, 'Axial', 40), (2, 'Screen', 30), (3, 'HBP', 20)))
        src = self.scan()
        col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        plan = self.lib.copy_plan(col, a, src)
        screen = next(s for s, (_n, desc) in plan['labels'].items() if desc == 'Screen')
        captures = {f['path'] for f in plan['files'] if f['series'] == screen}
        real = hva._one_file
        with ThreadPoolExecutor(4) as pool, mock.patch.object(
                hva, '_one_file', lambda p, *rest: 'capture' if p in captures else real(p, *rest)):
            res = self.lib.copy_into(col, [plan], get_executor=lambda: pool)
        self.assertEqual(res['new'], 60)
        self.assertEqual([x[1:] for x in res['skipped']], [(screen, 'capture', 30)])

    def test_from_one_set_into_another(self):
        a = self.study('a')
        src = self.scan()
        one = self.lib.create_anonymous('One', self.home, 'HCC')
        self.add(one, [a], src)
        first = self.rows(one)[0]['study_uid']
        two = self.lib.create_anonymous('Two', self.home, 'HCC')
        res = self.add(two, [first], one)
        self.assertEqual((res['new'], res['failed']), (5, 0))
        self.assertNotEqual(self.rows(two)[0]['study_uid'], first)


class Patients(unittest.TestCase):
    def test_same_patient(self):
        hong = ('123', 'HONG GILDONG', '19700315')
        for other, same in [
                (hong, True), (('123', '홍길동', '19700315'), True),
                (('123', 'hong gildong', ''), True), (('123', '', ''), True),
                (('123', 'KIM', '19800101'), False), (('123', 'KIM', ''), False),
                (('124', 'HONG GILDONG', '19700315'), False), (('', 'HONG GILDONG', '19700315'), False)]:
            self.assertEqual(_same_patient(hong, other), same, other)
            self.assertEqual(_same_patient(other, hong), same, other)
        # no usable ID: name and birth date, both
        self.assertTrue(_same_patient(('', 'HONG', '19700315'), ('0000', 'HONG', '19700315')))
        self.assertFalse(_same_patient(('', 'HONG', ''), ('', 'HONG', '')))
        # sets that were anonymised before: every study may be someone else
        self.assertFalse(_same_patient(('Anonymous', 'Anonymous', ''), ('Anonymous', 'Anonymous', '')))

    def test_prefix(self):
        self.assertEqual(anon_prefix(' hcc 2026/a '), 'HCC2026A')
        self.assertEqual(anon_prefix('간암'), '')
        self.assertEqual(anon_prefix('-_-'), '')


class Linking(Case):
    def setUp(self):
        super().setUp()
        self.a = self.study('a')
        self.src_id = self.scan()
        self.col = self.lib.create_anonymous('HCC', self.home, 'HCC')
        self.add(self.col, [self.a], self.src_id)
        self.folder = self.lib.root_path(self.col)

    def test_table(self):
        (row,) = self.lib.linking_table(self.col)
        new = self.rows(self.col)[0]
        self.assertEqual(row, ('HCC-001', '12345678', 'HONG GILDONG', '19700315', '20261201',
                               new['study_date'], 'Test study', 'A0001', self.a, new['study_uid']))
        self.assertEqual(self.lib.originals(self.col), {new['study_uid']: self.a})
        self.assertEqual(self.lib.linking_table(self.src_id), [])

    def test_survives_the_list_and_the_index(self):
        """Off the list and back, and an index made anew: the numbers stay."""
        before = self.lib.linking_table(self.col)
        self.lib.remove_root(self.col)
        col, outcome, _ = self.lib.adopt_collection(self.folder)
        self.assertEqual(outcome, 'added')
        self.lib.clear_index()
        for rid in (self.src_id, col):
            self.lib.scan_root(rid)
        self.assertEqual(self.lib.linking_table(col), before)
        self.study('a2', study_date='20260501')
        self.lib.scan_root(self.src_id)
        a2 = next(r['study_uid'] for r in self.lib.studies() if r['study_date'] == '20260501')
        self.add(col, [a2], self.src_id)
        self.assertEqual([r['patient_id'] for r in self.rows(col)], ['HCC-001', 'HCC-001'])

    def test_another_library_cannot_add_without_the_table(self):
        other = self.library('other.db')
        src = self.scan(other)
        col, _o, _d = other.adopt_collection(self.folder)
        other.scan_root(col)
        self.assertEqual(self.rows(col, other)[0]['patient_id'], 'HCC-001')
        with self.assertRaises(NoLinkingKey):
            other.copy_plan(col, self.a, src)
        with self.assertRaises(NoLinkingKey):
            other.linking_table(col)
        # with the first library's file it can, and the patient is known there
        b = self.study('b', name='KIM', pid='2222', birth='19800101')
        a2 = self.study('a2', study_date='20260501')
        other.scan_root(src)
        dest = self.lib.export_to(os.path.join(self.dir, 'moved', 'lib.db'))
        other.import_from(dest)
        self.assertEqual(other.linking_table(col), self.lib.linking_table(self.col))
        res = self.add(col, [b, a2], src, other)
        self.assertEqual(res['new'], 10)
        self.assertEqual([r['patient_id'] for r in self.rows(col, other)],
                         ['HCC-001', 'HCC-001', 'HCC-002'])

    def test_a_number_used_by_another_pc_is_not_given_again(self):
        dest = self.lib.export_to(os.path.join(self.dir, 'moved', 'lib.db'))
        other = self.library('other.db')
        other.import_from(dest)
        src = next(r['id'] for r in other.roots() if r['kind'] == 'folder')
        col = next(r['id'] for r in other.roots() if r['kind'] == 'anonymized')
        b = self.study('b', name='KIM', pid='2222', birth='19800101')
        c = self.study('c', name='PARK', pid='3333', birth='19810101')
        other.scan_root(src)
        self.lib.scan_root(self.src_id)
        self.add(col, [b], src, other)                 # HCC-002, there
        self.lib.scan_root(self.col)
        self.add(self.col, [c], self.src_id)
        self.assertEqual([r['patient_id'] for r in self.rows(self.col)],
                         ['HCC-001', 'HCC-002', 'HCC-003'])

    def test_listed_as_a_folder_and_then_as_what_it_is(self):
        self.lib.remove_root(self.col)
        rid, _o, _d = self.lib.add_root(self.folder)
        self.assertIsNone(self.lib._anon_key(rid))
        same, outcome, _d = self.lib.adopt_collection(self.folder)
        self.assertEqual((same, outcome), (rid, 'added'))
        self.assertIsNotNone(self.lib._anon_key(rid))

    def test_wipe_erases_the_table(self):
        self.lib.wipe()
        conn = self.lib._conn()
        for table in ('anon_set', 'anon_study'):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))

    def test_a_lost_collection_file_is_written_again_as_what_it_was(self):
        """Or the next PC would take it for a collection that takes originals."""
        path = os.path.join(self.folder, hvc.MANIFEST)
        before = json.loads(read(path))
        for damage in (None, b'{"format'):
            os.remove(path)
            if damage:
                with open(path, 'wb') as f:
                    f.write(damage)
            self.assertTrue(self.lib.sync_collection(self.col))
            now = json.loads(read(path))
            self.assertEqual((now['format'], now['type']), (before['format'], before['type']))
        self.assertIsNotNone(self.lib.copy_plan(self.col, self.a, self.src_id)['secret'])

    def test_version_4_4_0_does_not_take_it_for_a_collection(self):
        """That version would copy originals into it."""
        data, _digest = hvc.load_manifest(self.folder)
        self.assertNotEqual(data['format'], 'hwangviewer-collection')
        kind = self.lib._conn().execute("SELECT kind FROM root WHERE id=?", (self.col,)).fetchone()[0]
        self.assertNotIn(kind, ('collection', 'folder'))
        data['format'] = 'hwangviewer-collection'          # and no half-way house here
        hvc.save_manifest(self.folder, data)
        with self.assertRaises(hvc.DamagedManifest):
            hvc.load_manifest(self.folder)

    def test_taking_out_and_adding_again(self):
        uid = self.rows(self.col)[0]['study_uid']
        date = self.rows(self.col)[0]['study_date']
        for path in self.lib.trash_list(self.col, uid):
            shutil.rmtree(path)
        self.lib.forget_copy(self.col, uid)
        self.assertEqual(self.lib.linking_table(self.col), [])
        self.add(self.col, [self.a], self.src_id)
        (row,) = self.rows(self.col)
        self.assertEqual((row['study_uid'], row['patient_id'], row['study_date']),
                         (uid, 'HCC-001', date))

    def test_names_that_cannot_be(self):
        with self.assertRaises(ValueError):
            self.lib.create_anonymous('X', self.home, '간암')
        with self.assertRaises(FileExistsError):
            self.lib.create_anonymous('HCC', self.home, 'HCC')
        self.assertEqual(self.lib._conn().execute("SELECT COUNT(*) FROM anon_set").fetchone(), (1,))

    def test_every_copy_reads_as_anonymised(self):
        for rel in self.files(self.folder):
            if rel.endswith('.dcm'):
                ds = pydicom.dcmread(os.path.join(self.folder, rel))
                self.assertEqual((ds.PatientIdentityRemoved, str(ds.PatientName)), ('YES', 'HCC-001'))


if __name__ == '__main__':
    unittest.main()
