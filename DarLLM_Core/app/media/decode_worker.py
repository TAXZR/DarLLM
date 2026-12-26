"""Turns a recording or the sound of a video into a WAV file, in a program of its own.

    python decode_worker.py <libsndfile library> <recording> <output.wav>

libsndfile reads WAV, MP3, FLAC, OGG and Opus (voice messages). The rest, such as
M4A and video, is read by the decoders of Windows. A damaged file can only end
this program, not DarLLM. It imports nothing from DarLLM, so it starts at once.
"""
import ctypes
import os
import sys
import wave
from array import array
from ctypes import POINTER, Structure, byref, c_int, c_int64, c_short, c_uint32, c_void_p, c_wchar_p

_FRAMES = 1 << 16
# Whisper hears nothing above this, and a long recording would fill the disk.
_RATE = 16000


class _Info(Structure):
    _fields_ = [("frames", c_int64), ("samplerate", c_int), ("channels", c_int), ("format", c_int),
                ("sections", c_int), ("seekable", c_int)]


def _writer(target: str, rate: int, channels: int) -> wave.Wave_write:
    output = wave.open(target, "wb")
    output.setnchannels(channels)
    output.setsampwidth(2)
    output.setframerate(rate)
    return output


def _mono(samples: array, channels: int) -> array:
    if channels == 1:
        return samples
    parts = [samples[index::channels] for index in range(channels)]
    return array("h", (sum(frame) // channels for frame in zip(*parts)))


def with_sndfile(library_path: str, source: str, target: str) -> bool:
    library = ctypes.CDLL(library_path)
    opener = library.sf_wchar_open if os.name == "nt" else library.sf_open
    opener.restype = c_void_p
    opener.argtypes = [c_wchar_p if os.name == "nt" else ctypes.c_char_p, c_int, POINTER(_Info)]
    library.sf_readf_short.restype = c_int64
    library.sf_readf_short.argtypes = [c_void_p, POINTER(c_short), c_int64]
    library.sf_close.argtypes = [c_void_p]
    info = _Info()
    stream = opener(source if os.name == "nt" else os.fsencode(source), 0x10, byref(info))
    if not stream or not 0 < info.channels <= 64 or info.samplerate <= 0:
        return False
    # Whole-number steps only: 48000 becomes 16000. Whisper brings the others there by itself.
    step = info.samplerate // _RATE if info.samplerate % _RATE == 0 else 1
    buffer = (c_short * (_FRAMES * info.channels))()
    left = array("h")
    with _writer(target, info.samplerate // step, 1) as output:
        while (count := library.sf_readf_short(stream, buffer, _FRAMES)) > 0:
            samples = array("h")
            samples.frombytes(memoryview(buffer).cast("B")[: count * info.channels * 2])
            left += _mono(samples, info.channels)
            whole = len(left) // step * step
            kept = left[:whole]
            if step > 1:  # The mean of each step also removes what is too high to keep.
                kept = array("h", (sum(group) // step for group in zip(*(kept[index::step] for index in range(step)))))
            output.writeframes(kept.tobytes())
            left = left[whole:]
        done = output.getnframes()
    library.sf_close(stream)
    return done > 0


# Media Foundation, the part of Windows that plays files. The numbers and the places
# of the functions are from mfapi.h, mfidl.h, mfobjects.h and mfreadwrite.h.

def _guid(text: str):
    import uuid

    return (ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le)


def _call(thing: c_void_p, place: int, *arguments) -> int:
    """Call one function of a COM object. Every argument already has its C type."""
    table = ctypes.cast(ctypes.cast(thing, POINTER(c_void_p))[0], POINTER(c_void_p))
    kind = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *(type(argument) for argument in arguments))
    return kind(table[place])(thing, *arguments)


def _pointer(value) -> c_void_p:
    return ctypes.cast(byref(value), c_void_p)


def with_windows(source: str, target: str) -> bool:
    audio = c_uint32(0xFFFFFFFD)  # MF_SOURCE_READER_FIRST_AUDIO_STREAM
    everything = c_uint32(0xFFFFFFFE)
    major, subtype = _guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f"), _guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
    channels, rate, bits = (_guid("37e48bf5-645e-4c5b-89de-ada9e29b696a"), _guid("5faeeae7-0290-4c31-9e8a-c534f68d9dba"),
                            _guid("f2deb57f-40fa-4764-aa33-ed4f2d1ff669"))
    sound, pcm = _guid("73647561-0000-0010-8000-00aa00389b71"), _guid("00000001-0000-0010-8000-00aa00389b71")

    platform, reading = ctypes.WinDLL("mfplat"), ctypes.WinDLL("mfreadwrite")
    ctypes.WinDLL("ole32").CoInitializeEx(None, 0)
    if platform.MFStartup(0x00020070, 1) < 0:
        return False
    reader = c_void_p()
    reading.MFCreateSourceReaderFromURL.argtypes = [c_wchar_p, c_void_p, c_void_p]
    if reading.MFCreateSourceReaderFromURL(source, None, byref(reader)) < 0:
        return False
    _call(reader, 4, everything, c_int(0))  # SetStreamSelection: no pictures of a video.
    if _call(reader, 4, audio, c_int(1)) < 0:
        return False

    def ask(plain: bool) -> bool:
        wanted = c_void_p()
        platform.MFCreateMediaType(byref(wanted))
        _call(wanted, 24, _pointer(major), _pointer(sound))  # SetGUID
        _call(wanted, 24, _pointer(subtype), _pointer(pcm))
        _call(wanted, 21, _pointer(bits), c_uint32(16))  # SetUINT32
        if not plain:  # Windows brings it to what Whisper needs, where it can.
            _call(wanted, 21, _pointer(channels), c_uint32(1))
            _call(wanted, 21, _pointer(rate), c_uint32(_RATE))
        return _call(reader, 7, audio, c_void_p(), wanted) >= 0  # SetCurrentMediaType

    if not ask(False) and not ask(True):
        return False
    current, count, speed = c_void_p(), c_uint32(), c_uint32()
    if _call(reader, 6, audio, _pointer(current)) < 0:  # GetCurrentMediaType
        return False
    _call(current, 7, _pointer(channels), _pointer(count))  # GetUINT32
    _call(current, 7, _pointer(rate), _pointer(speed))
    if not count.value or not speed.value:
        return False
    with _writer(target, speed.value, count.value) as output:
        while True:
            flags, sample = c_uint32(), c_void_p()
            # ReadSample
            if _call(reader, 9, audio, c_uint32(0), c_void_p(), _pointer(flags), c_void_p(), _pointer(sample)) < 0:
                break
            if sample:
                buffer, data, size = c_void_p(), c_void_p(), c_uint32()
                if _call(sample, 41, _pointer(buffer)) >= 0:  # ConvertToContiguousBuffer
                    if _call(buffer, 3, _pointer(data), c_void_p(), _pointer(size)) >= 0:  # Lock
                        output.writeframes(ctypes.string_at(data, size.value))
                        _call(buffer, 4)  # Unlock
                    _call(buffer, 2)  # Release
                _call(sample, 2)
            if flags.value & 0x3:  # An error, or the end.
                break
        return output.getnframes() > 0


def main() -> int:
    library, source, target = sys.argv[1:4]
    if with_sndfile(library, source, target) or (os.name == "nt" and with_windows(source, target)):
        sys.stdout.flush()
        os._exit(0)  # Without waiting for the decoders of Windows to close.
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
