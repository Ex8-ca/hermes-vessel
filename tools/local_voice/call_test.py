"""End-to-end call on the local engine, like a phone: stream recorded speech into Vessel's /ws?voice=local,
keep the mic open between turns, and log everything the phone would see. Saves the voice that came back.

Usage: python tools/local_voice/call_test.py [ws-url] wav1 [wav2 ...]   (16 kHz or 24 kHz mono WAVs)
"""
import asyncio, json, os, struct, sys, time, wave
from pathlib import Path

import aiohttp
import numpy as np

DATA = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes")) / "plugin-data" / "vessel"
TOKEN = (DATA / "pair_token").read_text().strip()
ARGS = [a for a in sys.argv[1:]]
URL = ARGS.pop(0) if ARGS and ARGS[0].startswith("ws") else "ws://127.0.0.1:8796/ws"
WAVS = ARGS
GAP = float(os.environ.get("GAP", "14"))


def load24(path):
    with wave.open(path) as w:
        rate, x = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
    if rate != 24000:
        n = int(len(x) * 24000 / rate)
        x = np.interp(np.arange(n) * (rate / 24000), np.arange(len(x)), x)
    return x.astype("<i2").tobytes()


async def main():
    t0 = time.monotonic()
    got = bytearray()
    replies: list = []  # [arrival time of last audio, bytearray] per reply (audio arriving >2.5 s after the last)
    arrivals: list = []  # (arrival time, bytes) of every audio frame, to simulate the phone's playback
    log = []

    def note(kind, text=""):
        line = f"{time.monotonic() - t0:6.2f}s {kind} {text}".rstrip()
        log.append(line)
        print(line, flush=True)

    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"{URL}?t={TOKEN}&voice={os.environ.get('VOICE', 'local')}", max_msg_size=0) as ws:
            async def reader():
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.BINARY:
                        if not got:
                            note("first audio")
                        got.extend(msg.data)
                        now = time.monotonic()
                        arrivals.append((now, len(msg.data)))
                        if not replies or now - replies[-1][0] > 2.5:
                            replies.append([now, bytearray()])
                        replies[-1][0] = now
                        replies[-1][1].extend(msg.data)
                    elif msg.type == aiohttp.WSMsgType.TEXT:
                        d = json.loads(msg.data)
                        if d["type"] == "caption":
                            continue
                        note(d["type"], d.get("state") or d.get("role", "") + (": " + d.get("text", "") if d.get("text") else "")
                             + (d.get("detail") and f" ({d['detail']})" or "") + (d.get("message") or ""))
            rd = asyncio.create_task(reader())
            silence = b"\x00\x00" * 2400  # 100 ms

            async def stream(pcm):
                for i in range(0, len(pcm), 4800):
                    await ws.send_bytes(pcm[i:i + 4800].ljust(4800, b"\x00"))
                    await asyncio.sleep(0.1)

            await stream(silence * 15)
            for w in WAVS:
                note("USER SAYS", Path(w).stem)
                await stream(load24(w))
                await stream(silence * int(GAP * 10))
            await ws.send_str(json.dumps({"type": "stop"}))
            await asyncio.sleep(0.5)
            rd.cancel()
    out = Path(os.environ.get("OUT_DIR", ".")) / "call_test_out.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(got))
    print(f"\nreceived {len(got) / 48000:.1f}s of voice -> {out}")
    for i, (_, pcm) in enumerate(replies, 1):  # one file per reply, to check each one's ending
        with wave.open(str(out.with_name(f"call_test_reply_{i}.wav")), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(pcm))
    print(f"{len(replies)} replies -> {out.with_name('call_test_reply_N.wav')}")
    # Playback like the phone: start a reply when its first audio arrives (+ an optional head start), play at
    # 24 kHz, and count every time the next audio isn't there yet (a gap the user hears).
    for lead in (0.0, 0.5, 1.0):
        gaps, gap_s, clock = 0, 0.0, None
        for t, n in arrivals:
            if clock is None or t - clock > 2.5:   # a new reply: playback starts `lead` after its first audio
                clock = t + lead
            elif t > clock + 0.02:                  # ran dry: a gap until this audio arrived
                gaps += 1
                gap_s += t - clock
                clock = t
            clock += n / 48000
        print(f"playback with {lead:.1f}s head start: {gaps} gaps, {gap_s:.1f}s of silence")
    import array as _array
    pcm = _array.array("h", bytes(got))
    run = longest = runs = 0
    for v in pcm:  # digital silence inside the voice audio itself (>= 150 ms)
        if abs(v) < 8:
            run += 1
        else:
            if run >= 3600:
                runs += 1
                longest = max(longest, run)
            run = 0
    print(f"silent stretches inside the audio: {runs} (longest {longest / 24000:.2f}s)")


asyncio.run(main())
