"""Sentence chunking + per-clip audio finishing for any TTS path Vessel grows.

Ported from cainzjuss-cmd/parallel-ming-tts-voice-stack (MIT), files/dow_spool.py,
with the Ming/Windows specifics removed. The measured findings behind the numbers:

  * One sentence per chunk, hard cap ~160 chars: TTS decodes decay audibly past
    ~6 s of speech per generation ("after 160 the decay becomes very noticeable").
  * Decimals ("163.6 gigabytes") and abbreviations ("e.g.") are protected so the
    dot does not split a sentence.
  * Fragments under 25 chars are folded into a neighbour — "Done." as its own
    clip sounds broken and still pays a whole decode pass.
  * Edge-silence trim at -45dB: each generated clip carries its own dead air, so
    a 280 ms splice gap was heard as ~0.9 s until clips were trimmed (keep 50 ms).
  * atempo applied per clip, not on the concat, so pause gaps stay exact instead
    of stretching with the speech.

Env overrides: VESSEL_MAX_CHUNK (160), VESSEL_MAX_CHUNKS (24),
VESSEL_EDGE_FLOOR (-45dB), VESSEL_EDGES_OFF (1 = skip trimming).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile

__all__ = ["chunks", "trim_edges", "finish_clip", "duration"]

_PROT = "\x01"  # placeholder for a protected dot

_ABBREV = re.compile(r"(?i)\b(e\.g|i\.e|etc|dr|mr|mrs|ms|st|no|vs|approx|fig)\.")


def _cap() -> int:
    return int(os.environ.get("VESSEL_MAX_CHUNK", "160"))


def chunks(text: str) -> list[str]:
    """Split a reply into one-sentence TTS chunks.

    Splice gaps then always fall on real sentence boundaries, and each decode
    stays short enough that the ending doesn't smear. Sentences longer than the
    cap are cut at the nearest comma/semicolon/dash in the back half of the
    window (the punctuation stays with the head — a tail starting ", and..."
    is spoken with an odd leading pause), falling back to a space.
    """
    cap = _cap()
    clean = re.sub(r"\s+", " ", text).strip()
    # a stylizer/stray append after a sentence already ending "." leaves " . "
    clean = re.sub(r"(?<=[.!?…])\s+\.(?=\s|$)", "", clean)
    prot = re.sub(r"(?<=\d)\.(?=\d)", _PROT, clean)
    prot = _ABBREV.sub(lambda m: m.group(0)[:-1] + _PROT, prot)
    parts = [x.strip() for x in re.split(r"(?<=[.!?…])\s+", prot) if x.strip()]

    out: list[str] = []
    for x in parts:
        while len(x) > cap:
            head = x[:cap]
            cut = max([head.rfind(c) for c in ",;:—–"] + [-1])
            punc = cut >= cap // 2  # a real clause boundary near the cap
            if not punc:
                cut = head.rfind(" ")
            if cut < 1:
                cut = cap
            head_txt, rest = (x[: cut + 1], x[cut + 1:]) if punc else (x[:cut], x[cut:])
            out.append(head_txt.strip().replace(_PROT, "."))
            x = rest.strip().lstrip(" ,;:—–")
        if x:
            out.append(x.replace(_PROT, "."))

    # Fold anything tiny or letterless into its neighbour.
    res: list[str] = []
    for x in out:
        tiny = len(x) < 25 or not re.search(r"[A-Za-z]", x)
        if res and tiny and len(res[-1]) + 1 + len(x) <= cap:
            res[-1] = (res[-1] + " " + x).strip()
        else:
            res.append(x)
    if (
        len(res) > 1
        and res[0]
        and (len(res[0]) < 25 or not re.search(r"[A-Za-z]", res[0]))
        and len(res[0]) + 1 + len(res[1]) <= cap
    ):
        res[1] = (res[0] + " " + res[1]).strip()
        res.pop(0)
    return res[: int(os.environ.get("VESSEL_MAX_CHUNKS", "24"))]


def _ff(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error"] + args,
        capture_output=True, text=True, timeout=timeout,
    )


def duration(path: str) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except (ValueError, AttributeError):
        return 0.0


def trim_edges(path: str, out_dir: str | None = None) -> str:
    """Trim leading/trailing silence from one generated clip (keep 50 ms).

    Returns the trimmed file's path, or the original if trimming is disabled,
    failed, or ate too much (>65% of the clip — the floor caught real speech).
    """
    if os.environ.get("VESSEL_EDGES_OFF"):
        return path
    floor = os.environ.get("VESSEL_EDGE_FLOOR", "-45dB")
    out_dir = out_dir or tempfile.gettempdir()
    outp = os.path.join(out_dir, "edge_" + os.path.basename(path))
    af = (
        "silenceremove=start_periods=1:start_duration=0.05:start_threshold={f}:detection=peak,"
        "areverse,"
        "silenceremove=start_periods=1:start_duration=0.05:start_threshold={f}:detection=peak,"
        "areverse"
    ).format(f=floor)
    _ff(["-i", path, "-af", af, "-c:a", "pcm_s16le", outp])
    if not os.path.isfile(outp) or os.path.getsize(outp) < 4000:
        return path
    if duration(outp) < max(0.4, 0.35 * duration(path)):
        return path
    return outp


def finish_clip(path: str, atempo: float = 1.0, out_dir: str | None = None) -> str:
    """Per-clip post-processing: edge trim, then this voice's measured tempo.

    atempo is applied per clip (not on the concat) so inter-sentence gaps stay
    exact. A no-op tempo (within 2%) skips the extra ffmpeg pass.
    """
    pth = trim_edges(path, out_dir)
    if abs(atempo - 1.0) > 0.02:
        out_dir = out_dir or tempfile.gettempdir()
        o = os.path.join(out_dir, "tempo_" + os.path.basename(path))
        _ff(["-i", pth, "-filter:a", "atempo=%.3f" % atempo, "-c:a", "pcm_s16le", o])
        if os.path.isfile(o) and os.path.getsize(o) > 4000:
            return o
    return pth
