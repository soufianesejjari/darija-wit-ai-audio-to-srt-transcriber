# -*- coding: utf-8 -*-
"""
Core transcription logic: VAD segmentation + Wit.ai transcription + SRT builder
"""
import os, io, math, json, time, wave, srt, shlex, tempfile, pathlib, logging, datetime, contextlib, collections, subprocess
from typing import List, Tuple, Dict, Optional

import requests
import webrtcvad

# Config
API_URL      = "https://api.wit.ai/speech?v=20210928"
FRAME_MS     = 30
VAD_AGGR     = 2
PADDING_MS   = 300
MIN_DUR_S    = 0.55
MAX_DUR_S    = 30.0
MERGE_GAP_S  = 0.35
PAD_EDGE_S   = 0.00
RATE_LIMIT_QPS = 3.0
MAX_RETRIES  = 4
TIMEOUT_S    = 90

logging.basicConfig(level="INFO", format="%(levelname)s: %(message)s")

def get_token() -> str:
    tok = os.environ.get("WIT_TOKEN") or os.environ.get("WIT_SERVER_TOKEN")
    if not tok:
        raise RuntimeError("WIT_TOKEN not set. Please provide in .env or environment.")
    if not tok.lower().startswith("bearer "):
        tok = "Bearer " + tok
    return tok

def to_16k_mono_wav(src_path: str) -> str:
    src = pathlib.Path(src_path)
    out = src.with_suffix("").name + "_16k.wav"
    cmd = f'ffmpeg -y -i {shlex.quote(str(src))} -ac 1 -ar 16000 -sample_fmt s16 {shlex.quote(out)}'
    subprocess.run(cmd, shell=True, check=True)
    return out

def read_wave(path: str):
    with contextlib.closing(wave.open(path, 'rb')) as wf:
        pcm = wf.readframes(wf.getnframes())
        return pcm, wf.getframerate()

def write_wav_bytes(pcm_bytes: bytes, path: str, sample_rate: int = 16000):
    with wave.open(path, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)

def frame_generator(frame_ms: int, audio: bytes, sample_rate: int):
    n = int(sample_rate * (frame_ms/1000.0) * 2)
    for i in range(0, len(audio), n):
        yield audio[i:i+n]

def vad_collect(sample_rate: int, frame_ms: int, padding_ms: int, vad: webrtcvad.Vad, frames: List[bytes]):
    num_padding = int(padding_ms / frame_ms)
    ring_buffer = collections.deque(maxlen=num_padding)
    triggered = False
    voiced_frames = []
    start_idx = 0
    i = 0
    full_frame_len = int(sample_rate * (frame_ms/1000.0) * 2)
    for f in frames:
        is_full = len(f) == full_frame_len
        is_speech = vad.is_speech(f, sample_rate) if is_full else False
        if not triggered:
            ring_buffer.append((f, is_speech))
            if sum(1 for _, s in ring_buffer if s) > 0.6 * ring_buffer.maxlen:
                triggered = True
                start_idx = i - len(ring_buffer) + 1
                voiced_frames = [x[0] for x in ring_buffer]
                ring_buffer.clear()
        else:
            voiced_frames.append(f)
            ring_buffer.append((f, is_speech))
            if sum(1 for _, s in ring_buffer if not s) > 0.6 * ring_buffer.maxlen:
                yield (start_idx, voiced_frames[:])
                triggered = False
                voiced_frames = []
                ring_buffer.clear()
        i += 1
    if voiced_frames:
        yield (start_idx, voiced_frames)

def frames_to_segments(sample_rate: int, frame_ms: int, seg_frames: List[Tuple[int, List[bytes]]]):
    out = []
    frame_sec = frame_ms / 1000.0
    for start_idx, frs in seg_frames:
        start_s = start_idx * frame_sec
        end_s = (start_idx + len(frs)) * frame_sec
        out.append((start_s, end_s, b"".join(frs)))
    return out

def post_wit(wav_bytes: bytes, token: str) -> Dict:
    headers = {"Authorization": token, "Content-Type": "audio/wav"}
    r = requests.post(API_URL, headers=headers, data=wav_bytes, timeout=TIMEOUT_S)
    try:
        return r.json()
    except Exception:
        return {"error": r.text}

def compose_srt(items: List[Dict]) -> str:
    subs = []
    idx = 1
    for it in items:
        text = (it.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(it["start"]) + PAD_EDGE_S)
        end   = max(start + 0.8, float(it["end"]) - PAD_EDGE_S)
        subs.append(srt.Subtitle(index=idx, start=datetime.timedelta(seconds=start),
                                 end=datetime.timedelta(seconds=end), content=text))
        idx += 1
    return srt.compose(subs)

def transcribe_with_wit(input_path: str, out_srt: Optional[str] = None, out_json: Optional[str] = None):
    token = get_token()
    wav16 = to_16k_mono_wav(input_path)
    pcm, sr = read_wave(wav16)
    vad = webrtcvad.Vad(VAD_AGGR)
    frames = list(frame_generator(FRAME_MS, pcm, sr))
    seg_frames = list(vad_collect(sr, FRAME_MS, PADDING_MS, vad, frames))
    segments = frames_to_segments(sr, FRAME_MS, seg_frames)

    results = []
    for i, (start, end, seg_pcm) in enumerate(segments, 1):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            write_wav_bytes(seg_pcm, tmp.name, 16000)
            with open(tmp.name, "rb") as f:
                wav_bytes = f.read()
        resp = post_wit(wav_bytes, token)
        text = (resp.get("text") or "").strip()
        results.append({"i": i, "start": float(start), "end": float(end), "text": text, "raw": resp})

    base = pathlib.Path(wav16).stem
    srt_path  = out_srt  or f"{base}_wit.srt"
    json_path = out_json or f"{base}_wit.json"

    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(compose_srt(results))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    return srt_path, json_path
