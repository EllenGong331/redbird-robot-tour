"""Offline fallback WAV synthesis using the system eSpeak NG library."""
import ctypes as C
import ctypes.util
from pathlib import Path
import sys
import wave


def synthesize(text, destination):
    library = ctypes.util.find_library('espeak-ng') or ctypes.util.find_library('espeak')
    if not library:
        raise RuntimeError('未找到本地 eSpeak NG，无法生成离线语音')
    lib = C.CDLL(library)
    lib.espeak_Initialize.argtypes = [C.c_int, C.c_int, C.c_char_p, C.c_int]
    lib.espeak_Initialize.restype = C.c_int
    rate = lib.espeak_Initialize(2, 0, None, 0)  # synchronous retrieval
    if rate <= 0:
        raise RuntimeError('本地语音引擎初始化失败')
    pcm = bytearray()
    callback_type = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_short), C.c_int, C.c_void_p)
    @callback_type
    def callback(samples, count, events):
        if samples and count > 0:
            pcm.extend(C.string_at(samples, count * 2))
        return 0
    lib.espeak_SetSynthCallback.argtypes = [callback_type]
    lib.espeak_SetSynthCallback(callback)
    lib.espeak_SetVoiceByName.argtypes = [C.c_char_p]
    if lib.espeak_SetVoiceByName(b'cmn') != 0:
        raise RuntimeError('本地语音引擎缺少普通话语音')
    lib.espeak_Synth.argtypes = [C.c_void_p, C.c_size_t, C.c_uint, C.c_int, C.c_uint, C.c_uint, C.c_void_p, C.c_void_p]
    encoded = C.create_string_buffer(text.encode('utf-8'))
    code = lib.espeak_Synth(encoded, C.sizeof(encoded), 0, 1, 0, 1, None, None)
    lib.espeak_Synchronize()
    lib.espeak_Terminate()
    if code or not pcm:
        raise RuntimeError('本地语音合成失败')
    Path(destination).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(destination), 'wb') as output:
        output.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        output.writeframes(pcm)


if __name__ == '__main__':
    synthesize(sys.stdin.read(), sys.argv[1])
