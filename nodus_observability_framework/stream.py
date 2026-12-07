"""ExecutionBlock streaming — real-time typed execution event emission."""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

logger = logging.getLogger(__name__)

BLOCK_TYPES = frozenset({
    "start", "text", "tool_use", "tool_result", "thinking", "error", "end"
})


@dataclass
class ExecutionBlock:
    type: str
    run_id: str
    content: Any
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class _Subscriber:
    """One subscriber's pending blocks, at most *capacity* of them."""

    __slots__ = ("pending", "capacity", "dropped")

    def __init__(self, capacity: int) -> None:
        self.pending: deque[ExecutionBlock] = deque()
        self.capacity = capacity
        self.dropped = 0

    def offer(self, block: ExecutionBlock) -> bool:
        if len(self.pending) >= self.capacity:
            self.dropped += 1
            return False
        self.pending.append(block)
        return True


class BlockStream:
    """A run's execution blocks, delivered to any number of subscribers.

    Each subscriber has its own buffer of *buffer_size* blocks. The emitter
    never waits for a slow subscriber: when that buffer is full the new block
    is dropped for that subscriber only, counted in :attr:`dropped_blocks`,
    and the first drop per subscriber logs a warning.

    The end of the stream does not depend on buffer space: after
    :meth:`close`, every subscriber receives what is buffered for it and
    then its iteration ends. Through 0.1.0 the end-of-stream marker was
    queued like a block and dropped when the buffer was full, so that
    subscriber blocked forever; drops were silent (#6).
    """

    def __init__(self, run_id: str, buffer_size: int = 1000) -> None:
        self._run_id = run_id
        self._buffer_size = buffer_size
        self._blocks: list[ExecutionBlock] = []
        self._subscribers: list[_Subscriber] = []
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._closed = False
        self._dropped = 0

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def dropped_blocks(self) -> int:
        """Blocks dropped because a subscriber's buffer was full, summed over
        subscribers (a block dropped for two subscribers counts twice)."""
        with self._lock:
            return self._dropped

    def emit(self, block: ExecutionBlock) -> None:
        with self._changed:
            if self._closed:
                return
            if len(self._blocks) < self._buffer_size:
                self._blocks.append(block)
            for sub in self._subscribers:
                if not sub.offer(block):
                    self._dropped += 1
                    if sub.dropped == 1:
                        logger.warning(
                            "[BlockStream] run %s: a subscriber's buffer (%d) is full; "
                            "dropping blocks for it", self._run_id, sub.capacity,
                        )
            self._changed.notify_all()

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def subscribe(self) -> Iterator[ExecutionBlock]:
        sub = _Subscriber(self._buffer_size)
        with self._changed:
            for block in self._blocks:
                if not sub.offer(block):
                    break
            sub.dropped = 0   # replay overflow isn't a drop: those blocks weren't live
            self._subscribers.append(sub)
        try:
            while True:
                with self._changed:
                    while not sub.pending and not self._closed:
                        self._changed.wait()
                    if not sub.pending:
                        return          # closed, and everything buffered was delivered
                    block = sub.pending.popleft()
                yield block
        finally:
            with self._changed:
                try:
                    self._subscribers.remove(sub)
                except ValueError:
                    pass


class BlockStreamRegistry:
    def __init__(self) -> None:
        self._streams: dict[str, BlockStream] = {}
        self._lock = threading.Lock()

    def create(self, run_id: str, *, buffer_size: int = 1000) -> BlockStream:
        stream = BlockStream(run_id, buffer_size=buffer_size)
        with self._lock:
            self._streams[run_id] = stream
        return stream

    def get(self, run_id: str) -> Optional[BlockStream]:
        with self._lock:
            return self._streams.get(run_id)

    def close(self, run_id: str) -> None:
        with self._lock:
            stream = self._streams.pop(run_id, None)
        if stream is not None:
            stream.close()

    def active_run_ids(self) -> list[str]:
        with self._lock:
            return list(self._streams.keys())

    def __len__(self) -> int:
        with self._lock:
            return len(self._streams)


_REGISTRY: Optional[BlockStreamRegistry] = None
_REGISTRY_LOCK = threading.Lock()


def get_stream_registry() -> BlockStreamRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        with _REGISTRY_LOCK:
            if _REGISTRY is None:
                _REGISTRY = BlockStreamRegistry()
    return _REGISTRY


def emit_block(run_id: str, block_type: str, content: Any) -> bool:
    stream = get_stream_registry().get(run_id)
    if stream is None:
        return False
    block = ExecutionBlock(type=block_type, run_id=run_id, content=content)
    stream.emit(block)
    return True
