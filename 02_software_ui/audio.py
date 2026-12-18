"""Windows 麦克风录音与本地 faster-whisper 中文听写。

模块采用懒加载：没有安装 faster-whisper 时，文字模式仍可正常启动，
只有点击录音或调用听写接口时才会提示缺少依赖。
"""
from __future__ import annotations

import ctypes
import os
import tempfile
import wave
from functools import lru_cache
from pathlib import Path


_ALIAS = "smart_locker_mic"


def _mci(command: str) -> None:
    if os.name != "nt":
        raise RuntimeError("本地麦克风录音目前使用 Windows 接口，请在 Windows 上运行")
    buf = ctypes.create_unicode_buffer(256)
    api = ctypes.windll.winmm
    error = api.mciSendStringW(command, buf, len(buf), None)
    if error:
        api.mciGetErrorStringW(error, buf, len(buf))
        raise OSError(buf.value)


class Microphone:
    def __init__(self) -> None:
        self.active = False

    def start(self) -> None:
        _mci(f"open new type waveaudio alias {_ALIAS}")
        try:
            _mci(f"set {_ALIAS} alignment 2 bitspersample 16 samplespersec 16000 channels 1 bytespersec 32000")
            _mci(f"record {_ALIAS}")
            self.active = True
        except Exception:
            self.close()
            raise

    def stop(self, target: Path) -> None:
        if not self.active:
            raise RuntimeError("当前没有正在进行的录音")
        try:
            _mci(f"stop {_ALIAS}")
            _mci(f'save {_ALIAS} "{target}"')
        finally:
            self.close()

    def close(self) -> None:
        if self.active:
            try:
                _mci(f"close {_ALIAS}")
            finally:
                self.active = False


@lru_cache(maxsize=1)
def _model():
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("听写需要安装 faster-whisper；原实验环境已经包含它") from exc
    root = os.getenv("WHISPER_MODEL_ROOT", r"D:\HackFlows\04-模型\whisper")
    os.environ["HF_HUB_OFFLINE"] = "1"
    return WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2,
                        local_files_only=True, download_root=root)


def transcribe_wav_bytes(data: bytes) -> str:
    if not data:
        raise ValueError("没有收到录音数据")
    with tempfile.TemporaryDirectory(prefix="smart-locker-asr-") as folder:
        path = Path(folder) / "voice.wav"
        path.write_bytes(data)
        with wave.open(str(path), "rb") as wav:
            if wav.getnframes() < wav.getframerate() // 4:
                raise ValueError("录音太短，请说完后再结束录音")
        segments, _ = _model().transcribe(
            str(path), language="zh", beam_size=5, vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt="储物柜有一号门、二号门、三号门、四号门。请用简体中文记录用户有关柜门的问题和指令。",
        )
        return "".join(segment.text for segment in segments).strip()
