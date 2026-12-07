"""#6: a BlockStream subscriber always learns the stream ended, and blocks
dropped for a slow subscriber are counted and logged.

Consumers run in daemon threads joined with a timeout, so a regression shows
up as a failure, not a hung test run."""
import logging
import threading

from nodus_observability_framework.stream import BlockStream, ExecutionBlock


def _consume(it, timeout=5.0):
    got = []

    def run():
        for b in it:
            got.append(b.content)
        got.append("<end>")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    return got, t.is_alive()


def _block(content, kind="text"):
    return ExecutionBlock(kind, "run-1", content)


def test_a_full_subscriber_still_sees_the_end(caplog):
    # The issue's reproduction.
    s = BlockStream("run-1", buffer_size=3)
    s.emit(_block(None, "start"))
    it = s.subscribe()
    assert next(it).type == "start"          # registered
    with caplog.at_level(logging.WARNING):
        for i in range(5):                   # 5 blocks into a 3-slot buffer
            s.emit(_block(i))
    s.close()
    got, hung = _consume(it)
    # Through 0.1.0: [0, 1, 2] and the consumer blocked forever.
    assert not hung
    assert got == [0, 1, 2, "<end>"]
    assert s.dropped_blocks == 2
    assert caplog.text.count("dropping blocks") == 1   # once per subscriber, not per block


def test_close_wakes_a_subscriber_waiting_on_an_empty_buffer():
    s = BlockStream("run-1")
    it = s.subscribe()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("got", list(it)), daemon=True)
    t.start()
    s.emit(_block("a"))
    s.close()
    t.join(5)
    assert not t.is_alive()
    assert [b.content for b in result["got"]] == ["a"]


def test_a_late_subscriber_to_a_closed_full_stream_ends():
    s = BlockStream("run-1", buffer_size=2)
    for i in range(2):
        s.emit(_block(i))
    s.close()
    got, hung = _consume(s.subscribe())
    # Through 0.1.0 the replay filled the queue, the sentinel was dropped, and it hung.
    assert not hung and got == [0, 1, "<end>"]
    assert s.dropped_blocks == 0           # replay overflow isn't a live drop


def test_drops_are_per_subscriber():
    s = BlockStream("run-1", buffer_size=2)
    slow, fast = s.subscribe(), s.subscribe()
    s.emit(_block("x"))
    assert next(slow).content == "x" and next(fast).content == "x"   # both registered
    fast_got = []
    for i in range(3):
        s.emit(_block(i))
        fast_got.append(next(fast).content)    # fast keeps up
    s.close()
    slow_got, hung = _consume(slow)
    assert not hung
    assert fast_got == [0, 1, 2]
    assert slow_got == [0, 1, "<end>"]
    assert s.dropped_blocks == 1


def test_no_drops_when_the_subscriber_keeps_up():
    s = BlockStream("run-1", buffer_size=2)
    it = s.subscribe()
    s.emit(_block(0))
    assert next(it).content == 0
    for i in range(1, 10):
        s.emit(_block(i))
        assert next(it).content == i
    s.close()
    assert _consume(it) == (["<end>"], False)
    assert s.dropped_blocks == 0


def test_a_subscriber_that_stops_early_is_unregistered():
    s = BlockStream("run-1")
    it = s.subscribe()
    s.emit(_block(0))
    next(it)
    it.close()
    s.emit(_block(1))                   # no subscriber left, so no drop either
    assert s.dropped_blocks == 0
    assert s._subscribers == []
