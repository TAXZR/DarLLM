"""Turns one piece of text into a WAV file, in a program of its own.

    python speak_worker.py <sherpa-onnx-c-api library> <output.wav>

Runs inside the folder of the voice model and reads {"text", "lang", "voice",
"threads"} as JSON from its input. The official command line tool of the engine
cannot take Arabic on Windows, but its library can. A fault in the library ends
this program and not DarLLM. It imports nothing from DarLLM, so it starts at once.
"""
import ctypes
import json
import os
import sys
import wave
from array import array
from ctypes import POINTER, Structure, c_char_p, c_float, c_int32, c_void_p


def _struct(name: str, **fields) -> type:
    return type(name, (Structure,), {"_fields_": list(fields.items())})


# sherpa-onnx/c-api/c-api.h of v2.0.4. Every kind of model has its place in the
# configuration, so those that are not used must be there too.
_Vits = _struct("Vits", **dict.fromkeys(("model", "lexicon", "tokens", "data_dir"), c_char_p),
                noise_scale=c_float, noise_scale_w=c_float, length_scale=c_float, dict_dir=c_char_p)
_Matcha = _struct("Matcha", **dict.fromkeys(("acoustic_model", "vocoder", "lexicon", "tokens", "data_dir"), c_char_p),
                  noise_scale=c_float, length_scale=c_float, dict_dir=c_char_p)
_Kokoro = _struct("Kokoro", **dict.fromkeys(("model", "voices", "tokens", "data_dir"), c_char_p), length_scale=c_float,
                  **dict.fromkeys(("dict_dir", "lexicon", "lang"), c_char_p))
_Kitten = _struct("Kitten", **dict.fromkeys(("model", "voices", "tokens", "data_dir"), c_char_p), length_scale=c_float,
                  lexicon=c_char_p)
_Zipvoice = _struct(
    "Zipvoice", **dict.fromkeys(("tokens", "encoder", "decoder", "vocoder", "data_dir", "lexicon"), c_char_p),
    **dict.fromkeys(("feat_scale", "t_shift", "target_rms", "guidance_scale"), c_float))
_Pocket = _struct(
    "Pocket", **dict.fromkeys(("lm_flow", "lm_main", "encoder", "decoder", "text_conditioner", "vocab_json",
                               "token_scores_json"), c_char_p), voice_embedding_cache_capacity=c_int32)
_Supertonic = _struct("Supertonic", **dict.fromkeys(
    ("duration_predictor", "text_encoder", "vector_estimator", "vocoder", "tts_json", "unicode_indexer", "voice_style"),
    c_char_p))
_Model = _struct("Model", vits=_Vits, num_threads=c_int32, debug=c_int32, provider=c_char_p, matcha=_Matcha,
                 kokoro=_Kokoro, kitten=_Kitten, zipvoice=_Zipvoice, pocket=_Pocket, supertonic=_Supertonic)
_Config = _struct("Config", model=_Model, rule_fsts=c_char_p, max_num_sentences=c_int32, rule_fars=c_char_p,
                  silence_scale=c_float)
_Audio = _struct("Audio", samples=POINTER(c_float), n=c_int32, sample_rate=c_int32)
_Generation = _struct(
    "Generation", silence_scale=c_float, speed=c_float, sid=c_int32, reference_audio=c_void_p,
    reference_audio_len=c_int32, reference_sample_rate=c_int32, reference_text=c_char_p, num_steps=c_int32,
    extra=c_char_p, phoneme_codepoints=c_void_p, phoneme_codepoints_lens=c_void_p,
    phoneme_codepoints_num_sentences=c_int32, tokens=c_void_p, tokens_lens=c_void_p, tokens_num_sentences=c_int32)


def _library(path: str) -> ctypes.CDLL:
    # On Windows ``winmode`` 8 also looks for the other parts of the engine beside the library.
    library = ctypes.CDLL(path, winmode=8) if os.name == "nt" else ctypes.CDLL(path)
    library.SherpaOnnxCreateOfflineTts.restype = c_void_p
    library.SherpaOnnxCreateOfflineTts.argtypes = [POINTER(_Config)]
    library.SherpaOnnxOfflineTtsGenerateWithConfig.restype = POINTER(_Audio)
    library.SherpaOnnxOfflineTtsGenerateWithConfig.argtypes = [
        c_void_p, c_char_p, POINTER(_Generation), c_void_p, c_void_p]
    return library


def main() -> int:
    library = _library(sys.argv[1])
    job = json.loads(sys.stdin.buffer.read())
    config = _Config()
    config.model.num_threads = job["threads"]
    config.model.provider = b"cpu"
    config.max_num_sentences = 1
    # Names without a folder: the library cannot open a path with Arabic in it on Windows.
    names = {"duration_predictor": "duration_predictor.int8.onnx", "text_encoder": "text_encoder.int8.onnx",
             "vector_estimator": "vector_estimator.int8.onnx", "vocoder": "vocoder.int8.onnx", "tts_json": "tts.json",
             "unicode_indexer": "unicode_indexer.bin", "voice_style": "voice.bin"}
    for field, name in names.items():
        setattr(config.model.supertonic, field, name.encode())
    engine = library.SherpaOnnxCreateOfflineTts(ctypes.byref(config))
    if not engine:
        print("The voice model could not be opened.", file=sys.stderr)
        return 2
    wanted = _Generation(silence_scale=0.2, speed=1.0, sid=job["voice"], num_steps=8,
                         extra=json.dumps({"lang": job["lang"]}).encode())
    audio = library.SherpaOnnxOfflineTtsGenerateWithConfig(engine, job["text"].encode(), ctypes.byref(wanted), None, None)
    if not audio or audio.contents.n <= 0:
        print("The engine made no sound.", file=sys.stderr)
        return 3
    made = audio.contents
    samples = array("h", (int(max(-1.0, min(1.0, value)) * 32767) for value in made.samples[: made.n]))
    with wave.open(sys.argv[2], "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(made.sample_rate)
        output.writeframes(samples.tobytes())
    sys.stdout.flush()
    os._exit(0)  # Windows frees the memory at once. The library takes longer to do it.


if __name__ == "__main__":
    raise SystemExit(main())
