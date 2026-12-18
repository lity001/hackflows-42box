"""在用户按下录音键后采集 16 kHz PCM。识别仅使用已缓存的本地模型。"""
import ctypes
import os
import tempfile
import wave
from functools import lru_cache
from pathlib import Path


def mci(command):
    buf = ctypes.create_unicode_buffer(256)
    api = ctypes.windll.winmm
    error = api.mciSendStringW(command, buf, len(buf), None)
    if error:
        api.mciGetErrorStringW(error, buf, len(buf))
        raise OSError(buf.value)


class Microphone:
    def __init__(self):
        self.active = False

    def start(self):
        mci("open new type waveaudio alias pinea_demo_mic")
        try:
            mci("set pinea_demo_mic alignment 2 bitspersample 16 samplespersec 16000 channels 1 bytespersec 32000")
            mci("record pinea_demo_mic")
            self.active = True
        except OSError:
            mci("close pinea_demo_mic")
            raise

    def stop(self, target):
        try:
            mci("stop pinea_demo_mic")
            mci(f'save pinea_demo_mic "{target}"')
        finally:
            self.close()

    def close(self):
        if self.active:
            try:
                mci("close pinea_demo_mic")
            finally:
                self.active = False


@lru_cache(maxsize=1)
def model():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel
    return WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2,
                        local_files_only=True, download_root="D:/HackFlows/04-模型/whisper")


def transcribe(path):
    segments, _ = model().transcribe(str(path), language="zh", beam_size=5, vad_filter=True,
        condition_on_previous_text=False, initial_prompt="储物柜有一号门、二号门、三号门、四号门。请用简体中文记录用户有关柜门的问题和指令。")
    return "".join(seg.text for seg in segments).strip()


def capture(mic):
    with tempfile.TemporaryDirectory(prefix="pinea-voice-") as folder:
        path = Path(folder) / "mic.wav"
        mic.stop(path)
        with wave.open(str(path), "rb") as wav:
            if wav.getnframes() < wav.getframerate() // 4:
                raise ValueError("录音太短了。请点击开始录音，说完再点结束。")
        return path.read_bytes()


def transcribe_bytes(data):
    with tempfile.TemporaryDirectory(prefix="pinea-asr-") as folder:
        path = Path(folder) / "voice.wav"
        path.write_bytes(data)
        return transcribe(path)
