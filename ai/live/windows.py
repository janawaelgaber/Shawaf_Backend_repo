"""Testing/live.py rolling windows. Never enqueue video in Redis."""
from collections import deque
from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Thread
from time import monotonic

WINDOW = 2.0
STEP = 0.5


@dataclass
class Window:
    epoch: int
    begin: int
    samples: list


class RollingFrames:
    def __init__(self):
        self.epoch = 0
        self.serial = 0
        self.items = deque(maxlen=160)
        self.reset()

    def reset(self):
        self.epoch += 1
        self.items.clear()
        self.start = self.last = None

    def append(self, sample):
        if sample is None:
            self.reset()
            return
        now, image = sample
        if self.items:
            prev, previous = self.items[-1]
            if not 0 < now - prev <= 1 or previous.shape != image.shape:
                self.reset()
        if self.start is None:
            self.start = now
        self.items.append(sample)
        self.serial += 1
        while self.items and now - self.items[0][0] >= WINDOW - 1e-6:
            self.items.popleft()
        if len(self.items) < 8 or now - self.start < WINDOW - 1e-6:
            return
        if self.last is not None and now - self.last < STEP - 1e-5:
            return
        self.last = now
        return Window(self.epoch, self.serial - len(self.items), list(self.items))


def latest_windows(samples, rolling, stop):
    """Decode RTSP independently. Replace queued work when inference falls behind."""
    queue = Queue(maxsize=1)

    def produce():
        try:
            for sample in samples:
                if stop.is_set():
                    return
                item = rolling.append(sample)
                if item is None:
                    continue
                try:
                    queue.put_nowait(item)
                except Full:
                    try:
                        queue.get_nowait()
                    except Empty:
                        pass
                    queue.put_nowait(item)
        finally:
            rolling.reset()

    reader = Thread(target=produce, daemon=True)
    reader.start()
    while not stop.is_set() and reader.is_alive():
        try:
            window = queue.get(timeout=STEP)
        except Empty:
            continue
        if window.epoch == rolling.epoch and monotonic() - window.samples[-1][0] <= 1.5:
            yield window
