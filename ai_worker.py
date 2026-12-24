"""Background jobs for the AI panel.

Each job runs in a daemon thread, so an unanswered request cannot keep the app
open, and reports back through a queued Qt signal on the GUI thread.
"""
import itertools
import threading
import time

from PyQt6.QtCore import QObject, Qt, pyqtSignal


class Job:
    def __init__(self, job_id, kind, payload):
        self.id, self.kind, self.payload = job_id, kind, payload
        self.elapsed = 0.0
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def cancelled(self):
        return self._cancel.is_set()


class AiWorker(QObject):
    """done(job, result, error): exactly once per job, cancelled ones included,
    so that usage billed after a cancel is still recorded."""
    done = pyqtSignal(object, object, object)
    progress = pyqtSignal(object, int, int)
    _done = pyqtSignal(object, object, object)
    _progress = pyqtSignal(object, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ids = itertools.count(1)
        self._done.connect(self.done, Qt.ConnectionType.QueuedConnection)
        self._progress.connect(self.progress, Qt.ConnectionType.QueuedConnection)

    def start(self, kind, func, payload=None):
        """Run func(job) in a new thread."""
        job = Job(next(self._ids), kind, payload)

        def run():
            t0 = time.perf_counter()
            result = error = None
            try:
                result = func(job)
            except Exception as exc:
                error = exc
            job.elapsed = time.perf_counter() - t0
            self._emit(self._done, job, result, error)

        threading.Thread(target=run, name=f"ai-{kind}-{job.id}", daemon=True).start()
        return job

    def report(self, job, value, total):
        self._emit(self._progress, job, value, total)

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass          # the window was closed while the job was running
