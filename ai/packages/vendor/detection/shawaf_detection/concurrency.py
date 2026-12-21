"""Small thread helpers that let decoding, detection and tracking overlap.

PyAV decoding, PyTorch inference and most NumPy work release the GIL, so a producer thread
(decoding) and a consumer thread (tracking + writing) run concurrently with detection in the main
thread. Both helpers keep strict ordering and re-raise worker errors in the calling thread.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Generic, TypeVar

T = TypeVar("T")
_DONE = object()
_POLL_SECONDS = 0.1


class _Failure:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc


class BackgroundIterator(Generic[T]):
    """Pull items from ``iterable`` in a daemon thread, buffering at most ``maxsize`` of them."""

    def __init__(self, iterable: Iterable[T], maxsize: int) -> None:
        self._queue: queue.Queue = queue.Queue(maxsize=max(1, maxsize))
        self._stop = threading.Event()
        self.busy_seconds = 0.0
        self._thread = threading.Thread(
            target=self._run, args=(iter(iterable),), name="frame-decoder", daemon=True
        )
        self._thread.start()

    def _put(self, item: object) -> None:
        while not self._stop.is_set():
            try:
                self._queue.put(item, timeout=_POLL_SECONDS)
                return
            except queue.Full:
                continue

    def _run(self, iterator: Iterator[T]) -> None:
        try:
            while not self._stop.is_set():
                started = time.perf_counter()
                try:
                    item = next(iterator)
                except StopIteration:
                    break
                finally:
                    self.busy_seconds += time.perf_counter() - started
                self._put(item)
            self._put(_DONE)
        except BaseException as exc:  # noqa: BLE001 - re-raised in the consumer thread
            self._put(_Failure(exc))

    def __iter__(self) -> Iterator[T]:
        while True:
            item = self._queue.get()
            if item is _DONE:
                return
            if isinstance(item, _Failure):
                raise item.exc
            yield item  # type: ignore[misc]

    def close(self) -> None:
        """Stop the producer and wait for it, so its source can be closed safely afterwards."""
        self._stop.set()
        while self._thread.is_alive():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                self._thread.join(timeout=_POLL_SECONDS)


class OrderedWorker(Generic[T]):
    """Run ``handler`` on submitted items in one background thread, in submission order."""

    def __init__(self, handler: Callable[[T], None], maxsize: int) -> None:
        self._handler = handler
        self._queue: queue.Queue = queue.Queue(maxsize=max(1, maxsize))
        self._error: BaseException | None = None
        self._stop = threading.Event()
        self.busy_seconds = 0.0
        self._thread = threading.Thread(target=self._run, name="tracking-writer", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is _DONE:
                return
            if self._error is not None:
                continue  # drain after a failure; the error is raised in the caller
            started = time.perf_counter()
            try:
                self._handler(item)
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
                self._error = exc
            finally:
                self.busy_seconds += time.perf_counter() - started

    def _raise_if_failed(self) -> None:
        if self._error is not None:
            raise self._error

    def submit(self, item: T) -> None:
        self._raise_if_failed()
        while True:
            try:
                self._queue.put(item, timeout=_POLL_SECONDS)
                return
            except queue.Full:
                self._raise_if_failed()

    def finish(self) -> None:
        """Wait until every submitted item is handled, then re-raise any handler error."""
        self._queue.put(_DONE)
        self._thread.join()
        self._raise_if_failed()

    def abort(self) -> None:
        """Stop after an error elsewhere without waiting for queued work to be handled."""
        if not self._thread.is_alive():
            return
        self._error = self._error or RuntimeError("aborted")
        while True:
            try:
                self._queue.put(_DONE, timeout=_POLL_SECONDS)
                break
            except queue.Full:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
        self._thread.join()
