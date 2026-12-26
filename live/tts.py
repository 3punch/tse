"""Persian neural text-to-speech via Edge online voices (edge-tts), with MP3 cache.

Voices (`fa-IR-DilaraNeural` and `fa-IR-FaridNeural`) are native Persian neural
voices. Synthesized clips are cached on disk keyed by voice + cleaned text so
repeated alerts and briefings do not hit the network again.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import uuid
from pathlib import Path

from live.config import ROOT

VOICES: dict[str, str] = {
    "dilara": "fa-IR-DilaraNeural",
    "farid": "fa-IR-FaridNeural",
}
VOICE_LABELS: dict[str, str] = {
    "dilara": "دلارا (زنانه)",
    "farid": "فرید (مردانه)",
}
DEFAULT_VOICE = "dilara"
DEFAULT_RATE = "-4%"

CACHE_DIR = Path(os.environ.get(
    "TSE_TTS_CACHE_DIR", ROOT / "runtime_config" / "tts_cache"))
MAX_TEXT_CHARS = 1200
MIN_VALID_BYTES = 256
SYNTH_TIMEOUT_SEC = 40

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u2190-\u21FF]+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BULLET_RE = re.compile(r"(?m)^\s*(?:[-•*]|\d+[.)])\s+")
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_DECIMAL_RE = re.compile(r"(?<=\d)\.(?=\d)")
_SIGN_RE = re.compile(r"(?<![\d])([+−-])(?=\d)")
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


class TtsUnavailableError(RuntimeError):
    """The TTS provider could not produce audio right now."""


def clean_for_speech(text: str) -> str:
    """Turn UI/markdown text into smooth Persian prose for a neural voice."""
    t = str(text or "")
    t = _MD_LINK_RE.sub(r"\1", t)
    t = _BULLET_RE.sub("", t)
    t = _THOUSANDS_RE.sub("", t)
    t = _DECIMAL_RE.sub(" ممیز ", t)
    t = _SIGN_RE.sub(lambda m: " مثبت " if m.group(1) == "+" else " منفی ", t)
    t = t.replace("%", " درصد ").replace("٪", " درصد ")
    t = t.replace("|", "، ").replace(":", "، ")
    t = re.sub(r"[\r\n]+", ". ", t)
    t = re.sub(r"[*`#_~]+", "", t)
    t = _EMOJI_RE.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = t.translate(_FA_DIGITS)
    if len(t) > MAX_TEXT_CHARS:
        cut = t[:MAX_TEXT_CHARS]
        head, sep, _ = cut.rpartition(" ")
        t = (head if sep else cut).rstrip("،.؛") + "."
    return t


def _cache_path(clean: str, voice: str) -> Path:
    digest = hashlib.sha256(
        f"edge-tts-v1|{VOICES[voice]}|{DEFAULT_RATE}|{clean}".encode()
    ).hexdigest()[:32]
    return CACHE_DIR / f"{digest}.mp3"


def _prune_cache() -> None:
    """Best-effort bound on cached clips; never touch files created recently."""
    try:
        import time
        cutoff = time.time() - 3600
        clips = sorted(CACHE_DIR.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        excess = len(clips) - 300
        for p in clips[:max(0, excess)]:
            if p.stat().st_mtime < cutoff:
                try:
                    p.unlink()
                except OSError:
                    pass
    except OSError:
        pass


async def synthesize(text: str, voice: str = DEFAULT_VOICE) -> tuple[bytes, bool]:
    """Return `(mp3_bytes, from_cache)`. Raises ValueError or TtsUnavailableError."""
    if voice not in VOICES:
        raise ValueError("صدای گویندهٔ انتخاب‌شده معتبر نیست (dilara یا farid)")
    clean = clean_for_speech(text)
    if not clean:
        raise ValueError("متن قابل خواندن برای پخش صوتی وجود ندارد")

    target = _cache_path(clean, voice)
    try:
        if target.exists() and target.stat().st_size >= MIN_VALID_BYTES:
            return target.read_bytes(), True
    except OSError:
        pass

    try:
        import edge_tts
    except ImportError as exc:
        raise TtsUnavailableError("بستهٔ edge-tts روی سرور نصب نیست") from exc

    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_DIR / f"{target.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            comm = edge_tts.Communicate(clean, VOICES[voice], rate=DEFAULT_RATE)
            await asyncio.wait_for(comm.save(str(tmp)), timeout=SYNTH_TIMEOUT_SEC)
            if not tmp.exists() or tmp.stat().st_size < MIN_VALID_BYTES:
                raise TtsUnavailableError("خروجی صدا خالی یا ناقص بود")
            os.replace(tmp, target)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    except TtsUnavailableError:
        raise
    except Exception as exc:
        raise TtsUnavailableError(f"تولید صدا ممکن نشد: {type(exc).__name__}") from exc

    _prune_cache()
    return target.read_bytes(), False
