import multiprocessing
import os
import tempfile
from concurrent.futures import ProcessPoolExecutor

from PySide6.QtCore import QEventLoop, QObject, Qt, Signal
from PySide6.QtWidgets import QProgressDialog

import worker

PROCESSES = max(1, min(3, (os.cpu_count() or 2) // 2))


class Job:
    def __init__(self, done, visible):
        self.done, self.visible = done, visible
        self.future = None


class Jobs(QObject):
    changed = Signal()
    _arrived = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = set()
        self._pool = self._folder = None
        self._saved = (None, None)
        self._number = 0
        self._arrived.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    def _path(self, engine):
        state = engine, engine.revision
        if self._saved[0] != state:
            if self._folder is None:
                self._folder = tempfile.TemporaryDirectory(prefix="pdf-editor-",
                                                           ignore_cleanup_errors=True)
            if not self.active and self._saved[1]:
                self._remove_old()
            self._number += 1
            path = os.path.join(self._folder.name, f"{self._number}.pdf")
            with open(path, "wb") as f:
                f.write(engine.snapshot().data())
            self._saved = state, path
        return self._saved[1]

    def _remove_old(self):
        for name in os.listdir(self._folder.name):
            try:
                os.remove(os.path.join(self._folder.name, name))
            except OSError:
                pass

    def start(self, engine, task, *args, done=None, visible=False, **kwargs):
        job = Job(done, visible)
        path, name = (self._path(engine), engine.path) if engine else (None, None)
        for attempt in (1, 2):
            try:
                if self._pool is None:
                    self._pool = ProcessPoolExecutor(
                        PROCESSES, multiprocessing.get_context("spawn"))
                job.future = self._pool.submit(worker.run, path, name, task, args, kwargs)
                break
            except RuntimeError:
                self._pool = None
                if attempt == 2:
                    raise
        self.active.add(job)
        job.future.add_done_callback(lambda _: self._arrived.emit(job))
        self.changed.emit()
        return job

    def _finish(self, job):
        if job not in self.active:
            return
        self.active.discard(job)
        if not job.future.cancelled():
            try:
                good, value = job.future.result()
            except Exception as exc:
                good, value = False, f"The background process stopped. {exc}"
                self._pool = None
            if job.done:
                job.done(*((value, None) if good else (None, value)))
        self.changed.emit()

    def cancel(self, jobs):
        for job in jobs:
            if job in self.active:
                self.active.discard(job)
                job.future.cancel()
        self.changed.emit()

    def busy(self):
        return [job for job in self.active if job.visible]

    def wait(self, jobs, parent, label, stoppable=False):
        jobs = list(jobs)
        progress = QProgressDialog(label, "Stop" if stoppable else None, 0, len(jobs), parent)
        progress.setWindowTitle("PDF Editor")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)
        progress.setAutoReset(False)
        progress.setAutoClose(False)
        loop = QEventLoop()

        def update():
            left = sum(job in self.active for job in jobs)
            progress.setValue(len(jobs) - left)
            if not left:
                loop.quit()
        stopped = []
        progress.canceled.connect(lambda: (stopped.append(True), loop.quit()))
        self.changed.connect(update)
        update()
        if any(job in self.active for job in jobs):
            loop.exec()
        self.changed.disconnect(update)
        progress.canceled.disconnect()
        progress.close()
        progress.deleteLater()
        if stopped:
            self.cancel(jobs)
        return not stopped

    def close(self):
        self.active.clear()
        if self._pool:
            self._pool.shutdown(wait=True, cancel_futures=True)
            self._pool = None
        if self._folder:
            self._folder.cleanup()
            self._folder = None
        self._saved = (None, None)
