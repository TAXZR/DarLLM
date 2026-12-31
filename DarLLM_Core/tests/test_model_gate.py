"""The chat model is used by one at a time where that matters, and who waits is told why."""
import threading
import time

import pytest

from app.core.errors import ModelBusy
from app.core.model_gate import ModelGate
from app.core.turn import Turn, TurnStopped


def told(turn):
    seen = []
    turn.on_report = lambda progress: seen.append(progress["stage"])
    return seen


def in_background(work):
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def wait_for(condition):
    end = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_the_user_waits_for_the_phone_and_hears_why():
    gate, turn = ModelGate(), Turn()
    seen, order = told(turn), []

    def ask():
        with gate.use(turn):
            order.append("user")

    with gate.use(Turn(guest=True)):
        thread = in_background(ask)
        wait_for(lambda: seen)
        assert seen == ["wait_phone"] and not order
        order.append("phone")
    thread.join(5)
    assert order == ["phone", "user"] and seen == ["wait_phone", ""]


def test_answers_of_the_user_do_not_wait_for_each_other():
    gate = ModelGate()
    turn = Turn()
    with gate.use(None), gate.use(turn), gate.use(turn), gate.use(Turn()):
        pass
    assert not gate._users


def test_a_turn_that_is_in_does_not_wait_for_a_phone_that_waits_for_it():
    gate, turn = ModelGate(), Turn()
    with gate.use(turn), gate.use(Turn(guest=True)), gate.use(turn):
        pass


def test_a_stop_ends_the_wait():
    gate, turn = ModelGate(), Turn()
    turn.on_report = lambda _: turn.stop()
    with gate.use(Turn(guest=True)), pytest.raises(TurnStopped):
        with gate.use(turn):
            pass
    assert not gate._users


def test_a_drawing_has_the_memory_for_itself():
    gate, turn = ModelGate(), Turn()
    seen, entered = told(turn), threading.Event()
    over = threading.Event()

    def draw():
        with gate.alone(turn):
            entered.set()
            over.wait(5)

    phone = gate.use(Turn(guest=True))
    phone.__enter__()
    thread = in_background(draw)
    wait_for(lambda: seen)
    assert seen == ["wait_phone"] and not entered.is_set()
    phone.__exit__(None, None, None)
    assert entered.wait(5) and gate.drawing
    with pytest.raises(ModelBusy):  # A phone would wait for minutes without a word.
        with gate.use(Turn(guest=True)):
            pass
    other = Turn()
    heard, answered = told(other), threading.Event()

    def ask():
        with gate.use(other):
            answered.set()

    in_background(ask)
    wait_for(lambda: heard)
    assert heard == ["wait_drawing"] and not answered.is_set()
    over.set()
    assert answered.wait(5)
    thread.join(5)
    assert not gate.drawing
