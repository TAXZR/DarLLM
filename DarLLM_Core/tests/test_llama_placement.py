"""Where the engine put a model. The lines are from the log of llama.cpp b13368."""
import ctypes
import subprocess
import sys

import pytest

from app.core.errors import ModelBusy
from app.core.models import AIRequest
from app.core.orchestrator import Orchestrator
from app.core.turn import Turn
from app.providers import llama_server
from app.providers.llama_placement import Placement, PlacementLog, spilled
from app.services import card_memory as card
from app.services.card_memory import card_memory
from test_llama_cpp_engine import CORE, ENGINES, engine, real, server  # noqa: F401
from tiny_gguf import tiny_model

MB, GB = 1024**2, 1024**3
CARD = "0.00.3 I llama_prepare_model_devices: using device Vulkan0 (AMD Radeon RX 9070 XT) (0000:03:00.0) - 15652 MiB free"
SMALL_CARD = "0.00.3 I llama_prepare_model_devices: using device Vulkan0 (AMD Radeon(TM) Graphics) (unknown id) - 512 MiB free"
SIZE = "0.00.3 I print_info: file size   = 8.00 GiB (6.16 BPW) "
FITS = "0.00.3 I common_params_fit_impl: will leave 15323 >= 1024 MiB of free device memory, no changes needed"
# The same words without a card, about the RAM.
RAM_FITS = "0.00.3 I common_params_fit_impl: will leave 15743 >= 1024 MiB of system memory, no changes needed"
ALL_LAYERS = "0.00.5 I load_tensors: offloaded 25/25 layers to GPU"


def _buffer(name, megabytes):
    return f"0.00.5 I load_tensors: {name:>12} model buffer size = {megabytes:8.2f} MiB"


def _place(*lines, gpu=True):
    log = PlacementLog(gpu)
    for line in lines:
        log.read(line)
    return log.result()


def test_a_model_that_fits_is_on_the_card_though_its_words_stay_in_the_ram():
    place = _place(CARD, FITS, SIZE, ALL_LAYERS, _buffer("CPU_Mapped", 512), _buffer("Vulkan0", 7680))
    assert place == Placement("card", None, "AMD Radeon RX 9070 XT", 7680 * MB, 512 * MB)


def test_a_model_larger_than_the_card_is_split():
    # Parts that are in the RAM twice, as here, count once.
    place = _place(SMALL_CARD, SIZE, _buffer("CPU_REPACK", 6000), _buffer("CPU_Mapped", 6144), _buffer("Vulkan0", 2048))
    assert place == Placement("split", "no_room", "AMD Radeon(TM) Graphics", 2 * GB, 6 * GB)


def test_two_cards_count_together():
    other = CARD.replace("Vulkan0", "Vulkan1")
    place = _place(CARD, other, FITS.replace("will leave", "on all devices, no changes needed"), SIZE, _buffer("Vulkan0", 4096), _buffer("Vulkan1", 3900))
    assert (place.state, place.card, place.card_bytes) == ("card", "AMD Radeon RX 9070 XT", 7996 * MB)


@pytest.mark.parametrize("lines, gpu, reason", [
    ([RAM_FITS], True, "no_card"),
    ([CARD], True, "no_room"),
    ([RAM_FITS], False, "failed"),
])
def test_the_processor_alone_says_why(lines, gpu, reason):
    # The engine calls every layer "offloaded to GPU" here too, so that line proves nothing.
    place = _place(*lines, SIZE, ALL_LAYERS, _buffer("CPU_Mapped", 8192), gpu=gpu)
    assert (place.state, place.reason, place.card_bytes, place.ram_bytes) == ("cpu", reason, 0, 8 * GB)


@pytest.mark.parametrize("on_card, in_ram, moved", [
    # Counted by Windows on a 16 GB card, for a model of 5.6 GB.
    (5896605696, 105410560, 0),  # It fits.
    (3529895936, 79421440, 0),  # The engine split it by itself.
    (12070350848, 2504552448, 2504552448),  # The card was full, and the engine did not know.
    (128 * MB, 6 * GB, 0),  # A card inside the processor.
])
def test_what_windows_moved_from_a_full_card_is_noticed(on_card, in_ram, moved):
    assert spilled((on_card, in_ram)) == moved


def test_no_count_is_not_a_move():
    assert spilled(None) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows counts it")
def test_windows_answers_the_question():
    # This program draws nothing, so the counts are small, but they must be there or be None.
    counts = card_memory(4)
    assert counts is None or all(count >= 0 for count in counts)


class _Pdh:
    """Stands for pdh.dll, and gives these numbers for each kind of memory."""

    def __init__(self, kinds, *, refuses=""):
        self.kinds, self.refuses, self.open = kinds, refuses, 0

    def PdhOpenQueryW(self, _source, _data, query):
        self.open += 1
        return 0

    def PdhAddEnglishCounterW(self, _query, path, _data, counter):
        assert "pid_7_" in path
        counter._obj.value = 1 if "Dedicated" in path else 2
        return int(self.refuses == "add")

    def PdhCollectQueryData(self, _query):
        return int(self.refuses == "collect")

    def PdhGetFormattedCounterArrayW(self, counter, _kind, size, count, memory):
        values = self.kinds[counter.value - 1]
        items = (card._Item * len(values))()
        for item, (status, value) in zip(items, values):
            item.status, item.value = status, value
        size._obj.value, count._obj.value = ctypes.sizeof(items), len(values)
        if memory is None:
            return card._MORE_DATA if self.refuses != "size" else 0xC0000BBC
        ctypes.memmove(memory, items, ctypes.sizeof(items))
        return 0

    def PdhCloseQuery(self, _query):
        self.open -= 1


def test_the_memory_of_a_program_is_summed_over_the_cards(monkeypatch):
    monkeypatch.setattr(card.sys, "platform", "win32")
    # A counter that Windows calls invalid does not count.
    pdh = _Pdh([[(0, 5 * MB), (1, 3 * MB), (0xC0000BBA, 99 * MB)], [(0, 2 * MB)]])
    monkeypatch.setattr(card.ctypes, "WinDLL", lambda name: pdh, raising=False)
    assert card_memory(7) == (8 * MB, 2 * MB) and pdh.open == 0
    for refuses in ("add", "collect", "size"):
        pdh.refuses = refuses
        assert card_memory(7) is None and pdh.open == 0


# With no room for the model, the part that sees pictures was already on the card.
EYES = "0.00.304.876 I srv    load_model: [mtmd] estimated worst-case memory usage of mmproj is 1033.87 MiB (took 28.75 ms)"
SUMS = "0.16.517.765 I sched_reserve:    Vulkan0 compute buffer size =   124.50 MiB"
RAM_SUMS = "0.16.517.802 I sched_reserve: Vulkan_Host compute buffer size =    56.02 MiB"


@pytest.mark.parametrize("backend, held, pictures", [("Vulkan0", 1033.87 + 124.5, True), ("CPU", 124.5, False)])
def test_what_stays_on_a_card_without_room_for_the_model_is_told(backend, held, pictures):
    place = _place(CARD, EYES, SIZE, _buffer("CPU_Mapped", 8192), SUMS, RAM_SUMS, f"0.17 I mtmd_backends: using {backend} backend")
    assert (place.state, place.reason, place.pictures_on_card) == ("cpu", "no_room", pictures)
    assert place.held_bytes == pytest.approx(held * MB, abs=2)


def test_a_start_without_the_card_holds_nothing_there():
    place = _place(EYES, SIZE, _buffer("CPU_Mapped", 8192), "0.17 I mtmd_backends: using CPU backend", gpu=False)
    assert (place.reason, place.held_bytes, place.pictures_on_card) == ("failed", 0, False)


def test_the_count_of_windows_is_better_than_the_guess_of_the_engine(monkeypatch, tmp_path):
    process = type("P", (), {"pid": 5})()
    log = PlacementLog(True)
    for line in (CARD, SIZE, _buffer("CPU_Mapped", 8192), SUMS):
        log.read(line)
    server = llama_server.LlamaServer(tmp_path / "none")
    server._current = type("C", (), {"placement": log, "url": "x", "alive": True, "process": process})()
    monkeypatch.setattr(llama_server, "card_memory", lambda pid: (1340 * MB, 90 * MB))
    assert server.placement().held_bytes == 1340 * MB
    monkeypatch.setattr(llama_server, "card_memory", lambda pid: None)
    assert server.placement().held_bytes == int(124.5 * MB)


def test_without_the_specs_the_card_is_not_looked_at(monkeypatch, tmp_path):
    log = PlacementLog(True)
    for line in (CARD, SIZE, _buffer("Vulkan0", 8192), ALL_LAYERS):
        log.read(line)
    server = llama_server.LlamaServer(tmp_path / "none")
    process = type("P", (), {"pid": 5})()
    server._current = type("C", (), {"placement": log, "url": "x", "alive": True, "process": process})()
    asked = []
    monkeypatch.setattr(llama_server, "card_memory", asked.append)
    place = server.placement(look=False)
    assert place.card is None and place.card_bytes == 8192 * MB and not asked
    assert server.placement().card and asked == [5]


def test_an_unknown_log_is_not_guessed():
    assert _place("something else", ALL_LAYERS) is None


@real
def test_the_real_log_still_says_it(engine, server):  # noqa: F811
    assert server.placement() is None
    engine.load("gguf:a")
    place = server.placement()
    assert place.card_bytes + place.ram_bytes > 0
    assert place.reason == ("no_card" if place.card is None else place.reason)
    engine.unload("gguf:a")
    assert server.placement() is None


@real
def test_a_card_that_fails_is_told_and_can_be_tried_again(tmp_path, monkeypatch):
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(ENGINES))
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("DARLLM_MODEL_CONTEXT_WINDOW", "16384")
    monkeypatch.setenv("DARLLM_MODEL_MAX_OUTPUT_TOKENS", "1500")
    for name in ("chat", "other"):
        tiny_model(tmp_path / "models" / f"{name}.gguf", context=16384)
    start, broken = subprocess.Popen, [True]

    def popen(command, **options):
        if broken[0] and "none" not in command:
            command = [sys.executable, "-c", "raise SystemExit('vulkan failed')"]
        return start(command, **options)

    monkeypatch.setattr(llama_server.subprocess, "Popen", popen)
    app = Orchestrator(CORE, data_dir=tmp_path / "data")
    try:
        app.start()
        app.refresh_models()
        app.set_main_model("gguf:chat")
        assert app.engine_placement() is None
        turn, told = Turn(), []
        turn.on_report = told.append
        stream = app.built_in_engine.generate_stream(AIRequest("hi", metadata={"turn": turn}), "gguf:chat")
        next(stream)
        assert [item["stage"] for item in told] == ["load_cpu"]
        assert (app.engine_placement().state, app.engine_placement().reason) == ("cpu", "failed")
        with pytest.raises(ModelBusy):
            app.retry_card()
        stream.close()
        broken[0] = False
        app.retry_card()
        assert app.engine_placement() is None
        app.built_in_engine.load("gguf:chat")
        assert app.engine_placement().reason != "failed"
        # What is known is about the model that answers, not about any that is loaded.
        app.built_in_engine.load("gguf:other")
        assert app.engine_placement() is None
    finally:
        app.shutdown()
