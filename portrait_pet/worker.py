import threading

from PySide6.QtCore import QObject, Signal, Slot


class Worker(QObject):
    progress = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.cancelled = threading.Event()

    @Slot()
    def run(self):
        try:
            self.succeeded.emit(self.job(self.progress.emit, self.cancelled))
        except MemoryError:
            self.failed.emit("可用内存不足，当前任务已停止。请释放内存后重试。")
        except (RuntimeError, OSError, ValueError) as error:
            self.failed.emit(str(error))
        finally:
            self.finished.emit()
