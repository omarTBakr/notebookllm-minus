"""Talk to a running speech service the way the app will: stream a WAV, then ask for a reply.

    uv run --project speech python speech/try_service.py clip.wav [--url http://localhost:8090]

The clip is sent in 20 ms frames at real-time pace with a second of silence
after it, and every event is printed with the time it arrived. Then each
language's default voice says a sentence, and the time to the first audio is
printed. The audio is written next to the clip as <clip>.reply-<lang>.wav.
"""

import argparse
import asyncio
import json
import time
import wave
from pathlib import Path

import httpx
import numpy as np
import websockets

REPLIES = {"en": "The range is about one hundred kilometres.", "ar": "مدى الدراجة حوالي مئة كيلومتر."}


def load_16k(path: Path) -> np.ndarray:
    with wave.open(str(path)) as wav:
        rate, frames = wav.getframerate(), wav.readframes(wav.getnframes())
        audio = np.frombuffer(frames, dtype="<i2").astype(np.float32)
        if wav.getnchannels() == 2:
            audio = audio.reshape(-1, 2).mean(axis=1)
    if rate != 16000:
        audio = np.interp(np.arange(0, len(audio), rate / 16000), np.arange(len(audio)), audio)
    return audio.astype("<i2")


async def stream(url: str, audio: np.ndarray) -> None:
    ws_url = url.replace("http", "ws", 1) + "/stt?lang=auto"
    audio = np.concatenate([audio, np.zeros(16000, dtype="<i2")])
    frame = 320  # 20 ms
    started = time.perf_counter()
    async with websockets.connect(ws_url, max_size=1 << 20) as socket:

        async def send():
            for i in range(0, len(audio), frame):
                await socket.send(audio[i : i + frame].tobytes())
                await asyncio.sleep(0.02)
            await socket.send(json.dumps({"type": "end"}))

        sender = asyncio.create_task(send())
        speech_ends = (len(audio) - 16000) / 16000
        async for message in socket:
            event = json.loads(message)
            at = time.perf_counter() - started
            extra = f"  ({at - speech_ends:+.2f}s after speech ended)" if event["type"] == "final" else ""
            print(f"{at:6.2f}s {event['type']:12} {event.get('lang', '')} {event.get('text', '')}{extra}")
        await sender


def speak(url: str, out_prefix: Path) -> None:
    for lang, text in REPLIES.items():
        started = time.perf_counter()
        with httpx.stream("POST", f"{url}/tts", json={"text": text, "lang": lang}, timeout=60) as response:
            response.raise_for_status()
            rate = int(response.headers["x-sample-rate"])
            first, pcm = None, b""
            for chunk in response.iter_bytes():
                first = first or time.perf_counter() - started
                pcm += chunk
        out = out_prefix.with_name(f"{out_prefix.stem}.reply-{lang}.wav")
        with wave.open(str(out), "wb") as wav:
            wav.setnchannels(1), wav.setsampwidth(2), wav.setframerate(rate), wav.writeframes(pcm)
        voice = response.headers["x-voice"]
        print(f"tts {lang} {voice}: first audio after {first:.2f}s, {len(pcm) / 2 / rate:.1f}s of speech -> {out}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("clip", type=Path)
    parser.add_argument("--url", default="http://localhost:8090")
    args = parser.parse_args()
    print(httpx.get(f"{args.url}/health").json())
    asyncio.run(stream(args.url, load_16k(args.clip)))
    speak(args.url, args.clip)


if __name__ == "__main__":
    main()
