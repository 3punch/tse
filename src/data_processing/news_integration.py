"""
news_integration.py
-------------------
Telegram news  ->  category-based sentiment  ->  5-minute merge with TSE stock candles.

Base Directory : ~/Desktop/TSE_Project/
News Files     : parquet files under the base directory (final_5min/ excluded)
Stock Files    : ~/Desktop/TSE_Project/final_5min/*.parquet
Output         : ~/Desktop/TSE_Project/merged_stock_news_5m.parquet

Pipeline
--------
1. Sentiment & Categorization
   - Hugging Face Transformers (hooshvarelab/bert-fa-base-uncased-sentiment-digikala)
     produces a continuous polarity score in [-1.0, +1.0] via
         score = P(recommended) - P(not_recommended)
   - Deterministic Persian keyword lexicons assign each news item to one or more of
     the sector categories: Khodro, Bank, Bimeh, Daru, Petrochemic, Felez.
   - Inference runs in batches (batch_size 32/64) under torch autocast to bound RAM.
2. Time Alignment & Merging (DuckDB)
   - News is bucketed into 5-minute intervals per category (next-candle alignment).
   - Stock candles are joined to sector-matched news sentiment on (symbol, timestamp).
   - Missing intervals are forward-filled with the last observed value per symbol.
3. Export
   - Unified dataset written to merged_stock_news_5m.parquet
"""

import re
import sys
import json
import time
import logging
import hashlib
import tempfile
from contextlib import nullcontext
from pathlib import Path
from typing import Dict, List, Sequence, Set, Tuple, Any, Optional

import duckdb
import numpy as np
import pandas as pd

# --------------------------------------------------------------------------------------
# Console / logging
# --------------------------------------------------------------------------------------
try:  # make Persian text printable on legacy Windows consoles
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("NewsIntegration")

# --------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------
BASE_DIR = Path(r"C:\Users\goatt\OneDrive\Desktop\tse_project")
STOCK_DIR = BASE_DIR / "final_5min"
OUTPUT_PATH = BASE_DIR / "merged_stock_news_5m.parquet"
CACHE_DIR = BASE_DIR / ".cache"
NEWS_CACHE_PATH = CACHE_DIR / "news_sentiment_scored.parquet"

SENTIMENT_MODEL = "hooshvarelab/bert-fa-base-uncased-sentiment-digikala"
TEHRAN_TZ = "Asia/Tehran"
BUCKET_MINUTES = 5

CATEGORIES: List[str] = ["Khodro", "Bank", "Bimeh", "Daru", "Petrochemic", "Felez"]

# TSE tickers present in final_5min/ mapped onto the sector taxonomy above.
SYMBOL_CATEGORY_MAP: Dict[str, str] = {
    # --- Khodro (Automotive) ---
    "خودرو": "Khodro",
    # --- Bank (Banking / Financials) ---
    "وبملت": "Bank",
    "وامید": "Bank",
    # --- Bimeh (Insurance) ---
    "بپاس": "Bimeh",
    # --- Petrochemic (Petrochemical / Refining / Oil & Gas) ---
    "شپنا": "Petrochemic",
    "شتران": "Petrochemic",
    "شبندر": "Petrochemic",
    "شستا": "Petrochemic",
    "پارس": "Petrochemic",
    "پارسان": "Petrochemic",
    "مارون": "Petrochemic",
    "فارس": "Petrochemic",
    "تاپیکو": "Petrochemic",
    # --- Felez (Metals & Mining) ---
    "فملی": "Felez",
    "فولاد": "Felez",
    "کچاد": "Felez",
    "کگل": "Felez",
    "کگهر": "Felez",
    "میدکو": "Felez",
    "وغدیر": "Felez",
}

CATEGORY_LABELS_FA: Dict[str, str] = {
    "Khodro": "خودرو",
    "Bank": "بانک",
    "Bimeh": "بیمه",
    "Daru": "دارو",
    "Petrochemic": "پتروشیمی",
    "Felez": "فلزات",
}

# --------------------------------------------------------------------------------------
# Persian text normalization + sector keyword lexicons
# --------------------------------------------------------------------------------------
_PERSIAN_CHAR_MAP = {
    "\u064a": "\u06cc",  # Arabic YEH   -> Persian YEH
    "\u0649": "\u06cc",  # Alef maksura -> Persian YEH
    "\u0643": "\u06a9",  # Arabic KAF   -> Persian KAF
    "\u0629": "\u0647",  # TEH marbuta  -> HEH
    "\u0623": "\u0627", "\u0625": "\u0627", "\u0622": "\u0627",
    "\u0624": "\u0648", "\u0626": "\u06cc",
}
_DIACRITICS_RE = re.compile(r"[\u064b-\u0652\u0640\u0670\u200c\u200d\u200e\u200f]")
_ARABIC_DIGITS = str.maketrans(
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
    "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9",
    "0123456789" * 2,
)
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_HANDLE_RE = re.compile(r"@[A-Za-z0-9_]{3,}")
_WS_RE = re.compile(r"\s+")


def normalize_persian(text: str) -> str:
    """Normalize Persian text so keyword matching is robust.

    - unifies Arabic/Persian letter variants (ي/ك/ة ...)
    - strips diacritics, ZWNJ and directional marks
    - converts Arabic-Indic digits to ASCII digits
    - removes URLs / @handles and collapses whitespace
    """
    if not isinstance(text, str) or not text:
        return ""
    out = text.translate(_ARABIC_DIGITS)
    for src, dst in _PERSIAN_CHAR_MAP.items():
        out = out.replace(src, dst)
    out = _DIACRITICS_RE.sub(" ", out)
    out = _URL_RE.sub(" ", out)
    out = _HANDLE_RE.sub(" ", out)
    return _WS_RE.sub(" ", out).strip()


# Sector keyword lexicons (matched on normalized text, whole-word / whole-phrase).
CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "Khodro": [
        "خودرو", "خودرویی", "خودرو ها", "خودروساز", "خودروسازی", "خودروبر",
        "ایران خودرو", "ایرانخودرو", "سایپا", "پارس خودرو", "پارسخودرو",
        "زامیاد", "بهمن موتور", "کروز", "قطعات خودرو", "قطعه ساز", "قطعه سازی",
        "لاستیک", "تایر", "وانت", "سواری", "پژو", "سمند", "تیبا", "شاهین",
        "هایما", "دنا", "کوییک", "ساینا", "تارا", "رانا", "شماره گذاری",
        "واردات خودرو", "قیمت خودرو", "پیش فروش", "بازار خودرو", "صنعت خودرو",
        "شورای رقابت", "خودروی برقی", "صنایع خودروسازی",
    ],
    "Bank": [
        "بانک", "بانکی", "بانک ها", "بانکداری", "بانک مرکزی", "بانکمرکزی",
        "تسهیلات", "وام", "سپرده", "سپرده گذاری", "سپردهگذار", "نرخ سود",
        "سود بانکی", "سپرده بانکی", "کارمزد", "ضمانت نامه", "اعتباری",
        "موسسه اعتباری", "سیاست پولی", "پایه پولی", "نقدینگی", "بین بانکی",
        "شبای", "صرافی", "لیزینگ", "تامین سرمایه", "تامین مالی", "کفایت سرمایه",
        "رتبه اعتباری", "بدهی بانکی", "چک برگشتی", "سفته", "صندوق ضمانت",
        "شورای پول و اعتبار", "نرخ بهره", "پرداخت تسهیلات", "معوقات بانکی",
    ],
    "Bimeh": [
        "بیمه", "بیمه ای", "بیمهگر", "بیمه گذار", "بیمه ها", "خسارت",
        "دیه", "بیمه شخص ثالث", "بیمه عمر", "بیمه بدنه", "بیمه تکمیلی",
        "بیمه اتکایی", "اتکایی", "بیمه مرکزی", "صندوق بیمه", "پوشش بیمه",
        "کارشناس بیمه", "حق بیمه", "بیمه سلامت", "بیمه کارکنان", "بیمه نامه",
        "شرکت بیمه", "صنعت بیمه", "بازار بیمه", "بیمه گذاری", "تامین اجتماعی",
    ],
    "Daru": [
        "دارو", "دارویی", "دارو ها", "داروساز", "داروسازی", "داروخانه",
        "واکسن", "واکسیناسیون", "مواد اولیه دارویی", "سهمیه دارو", "ارز دارو",
        "کمبود دارو", "تولید دارو", "صنعت دارو", "بازار دارو", "قیمت دارو",
        "بیمار", "بیمارستان", "درمانی", "درمان", "وزارت بهداشت", "بهداشت",
        "سلامت", "پزشکی", "تجهیزات پزشکی", "آنتی بیوتیک", "مکمل", "آزمایشگاه",
        "پروانه ساخت", "دارو سازی", "داروسازان", "فارما",
    ],
    "Petrochemic": [
        "پتروشیمی", "پتروشیمیایی", "پترو", "پالایش", "پالایشگاه", "پالایشی",
        "نفت", "نفتی", "نفت خام", "فرآورده های نفتی", "فرآورده نفتی",
        "بنزین", "گازوئیل", "گازوییل", "میعانات", "میعانات گازی", "قیر",
        "اوپک", "هیدروکربن", "پلیمر", "پلی اتیلن", "متانول", "اوره",
        "اتیلن", "پروپیلن", "آروماتیک", "ال پی جی", "LPG", "مخازن نفت",
        "شرکت ملی نفت", "شرکت ملی پالایش", "گاز طبیعی", "سوخت", "شیمیایی",
        "مواد شیمیایی", "صنعت نفت", "صادرات نفت", "خوراک پالایشگاه",
        "بورس انرژی", "زغال سنگ", "صنایع پتروشیمی",
    ],
    "Felez": [
        "فولاد", "فولادی", "فولادساز", "فولادسازی", "فولاد مبارکه", "آهن",
        "آهن اسفنجی", "سنگ آهن", "کنسانتره", "گندله", "ذوب آهن", "ذوبآهن",
        "مس", "کاتد", "مس کاتدی", "آلومینیوم", "آلومینا", "بوکسیت",
        "معدن", "معدنی", "مواد معدنی", "معدنکاری", "استخراج معدن",
        "استخراج معادن", "طلا", "فلز", "فلزات", "فلزی", "سرب", "نیکل",
        "کروم", "مولیبدن", "شمش", "اسلب", "بیلت", "میلگرد", "تیرآهن",
        "ورق فولادی", "گل گهر", "گلگهر", "چادرملو", "میدکو", "هماتیت",
        "مگنتیت", "شرکت ملی مس", "صنایع معدنی", "صنعت فولاد", "اکسید روی",
    ],
}


def _build_category_patterns() -> Dict[str, "re.Pattern"]:
    patterns: Dict[str, "re.Pattern"] = {}
    for category, keywords in CATEGORY_KEYWORDS.items():
        # every alternative keeps its own word-boundary lookarounds
        alternatives = "|".join(rf"(?<!\w){re.escape(kw)}(?!\w)" for kw in keywords)
        patterns[category] = re.compile(alternatives)
    return patterns


_CATEGORY_PATTERNS = _build_category_patterns()


def classify_categories(normalized_text: str) -> List[str]:
    """Return every sector category whose lexicon matches the normalized text."""
    if not normalized_text:
        return []
    return [cat for cat, pat in _CATEGORY_PATTERNS.items() if pat.search(normalized_text)]


# --------------------------------------------------------------------------------------
# Persian sentiment scoring (Hugging Face Transformers)
# --------------------------------------------------------------------------------------
def resolve_device(preference: str = "auto"):
    """Resolve the torch device from a CLI preference ('auto' | 'cpu' | 'cuda')."""
    import torch

    if preference == "cpu":
        return torch.device("cpu")
    if preference == "cuda":
        if not torch.cuda.is_available():
            logger.warning("CUDA requested but unavailable -> falling back to CPU.")
            return torch.device("cpu")
        return torch.device("cuda")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


class PersianSentimentScorer:
    """Batched Persian sentiment scorer returning continuous polarity in [-1.0, +1.0].

    Uses `hooshvarelab/bert-fa-base-uncased-sentiment-digikala`, whose 3 labels are
    {no_idea, not_recommended, recommended}. Polarity is defined as

        score = P(recommended) - P(not_recommended)   in [-1.0, +1.0]

    Inference is executed in bounded batches under torch autocast (fp16 on CUDA,
    bf16 on CPU) to keep RAM/VRAM usage predictable.
    """

    def __init__(
        self,
        model_name: str = SENTIMENT_MODEL,
        device: str = "auto",
        batch_size: int = 32,
        max_length: int = 192,
        use_amp: bool = True,
    ) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.model_name = model_name
        self.batch_size = int(batch_size)
        self.max_length = int(max_length)
        self.use_amp = bool(use_amp)
        self.device = resolve_device(device)

        logger.info(
            "Loading sentiment model '%s' on device=%s (batch_size=%d, amp=%s)",
            model_name, self.device, self.batch_size, self.use_amp,
        )
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name)
        self.model.to(self.device).eval()

        # Map class indices by label name so we do not depend on label ordering.
        id2label = {int(k): str(v) for k, v in self.model.config.id2label.items()}
        self._pos_idx = self._find_label_index(id2label, "recommended")
        self._neg_idx = self._find_label_index(id2label, "not_recommended")
        logger.info("Sentiment label mapping %s -> pos=%d, neg=%d",
                    id2label, self._pos_idx, self._neg_idx)
        if self._pos_idx == self._neg_idx:
            raise ValueError(
                f"Positive/negative labels resolved to the same class index in {id2label}"
            )

        # fp16 autocast is CUDA-only; on CPU we opportunistically probe bfloat16.
        self._amp_dtype = torch.float16 if self.device.type == "cuda" else torch.bfloat16
        self._amp_active = bool(self.use_amp)
        if self.use_amp and self.device.type == "cpu":
            self._amp_active = self._probe_cpu_bf16()

    def _probe_cpu_bf16(self) -> bool:
        """Check whether the CPU supports bfloat16 autocast for this model."""
        import torch

        try:
            probe = self.tokenizer(["سلام"], return_tensors="pt")
            probe = {k: v.to(self.device) for k, v in probe.items()}
            with torch.inference_mode(), torch.autocast(device_type="cpu", dtype=torch.bfloat16):
                self.model(**probe)
            logger.info("CPU bfloat16 autocast enabled for batched inference.")
            return True
        except Exception as exc:  # pragma: no cover - hardware dependent
            logger.info("CPU autocast unavailable (%s) -> running fp32.", type(exc).__name__)
            return False

    @staticmethod
    def _find_label_index(id2label: Dict[int, str], wanted: str) -> int:
        """Resolve a class index by label name.

        Exact matches win; otherwise the shortest label containing `wanted` is used so
        that 'recommended' never resolves to 'not_recommended'.
        """
        wanted = wanted.lower().strip()
        for idx, label in id2label.items():
            if label.lower().strip() == wanted:
                return idx
        candidates = sorted(
            (len(label), idx)
            for idx, label in id2label.items()
            if wanted in label.lower()
        )
        if not candidates:
            raise ValueError(f"Label '{wanted}' not found in model config: {id2label}")
        return candidates[0][1]

    def _autocast(self):
        """Return an autocast context manager, or a no-op context when AMP is disabled."""
        import torch

        if not self._amp_active:
            return nullcontext()
        if self.device.type == "cuda":
            return torch.autocast(device_type="cuda", dtype=torch.float16)
        return torch.autocast(device_type="cpu", dtype=self._amp_dtype)

    def score(self, texts: Sequence[str], log_every: int = 25) -> np.ndarray:
        """Score a list of raw (un-normalized) texts. Returns float array in [-1, 1]."""
        import torch

        total = len(texts)
        out = np.zeros(total, dtype=np.float32)
        if total == 0:
            return out

        self.model.eval()
        bs = max(1, self.batch_size)
        started = time.time()

        with torch.inference_mode():
            for start in range(0, total, bs):
                chunk = [t if isinstance(t, str) and t.strip() else "\u062f\u0627\u062f\u0647"
                         for t in texts[start:start + bs]]
                enc = self.tokenizer(
                    chunk,
                    padding=True,
                    truncation=True,
                    max_length=self.max_length,
                    return_tensors="pt",
                )
                enc = {k: v.to(self.device) for k, v in enc.items()}
                try:
                    with self._autocast():
                        logits = self.model(**enc).logits
                except RuntimeError as exc:  # e.g. unsupported CPU autocast path
                    if self._amp_active:
                        logger.warning("Disabling autocast after runtime error: %s", exc)
                        self._amp_active = False
                        logits = self.model(**enc).logits
                    else:
                        raise
                probs = torch.softmax(logits.float(), dim=-1).cpu().numpy()
                out[start:start + len(chunk)] = (
                    probs[:, self._pos_idx] - probs[:, self._neg_idx]
                ).astype(np.float32)

                done = min(start + bs, total)
                if log_every and (done % (bs * log_every) == 0 or done == total):
                    rate = done / max(time.time() - started, 1e-6)
                    logger.info("  sentiment %d/%d (%.0f texts/s)", done, total, rate)

        return np.clip(out, -1.0, 1.0)


# --------------------------------------------------------------------------------------
# News discovery / loading (DuckDB)
# --------------------------------------------------------------------------------------
def discover_news_files(base_dir: Path, stock_dir: Path, output_path: Path) -> List[Path]:
    """Collect news parquet files under `base_dir`, excluding the stock folder.

    Handles both layouts: files placed directly in the base directory, and files
    nested in archive sub-folders (e.g. telegram-history/2025/07/16/*.parquet).
    """
    excluded_dirs = {stock_dir.resolve(), CACHE_DIR.resolve()}
    found: List[Path] = []

    for path in base_dir.rglob("*.parquet"):
        resolved = path.resolve()
        if resolved == output_path.resolve():
            continue
        # never re-ingest this pipeline's own exports (e.g. merged_stock_news_5m*.parquet)
        if resolved.name.startswith(output_path.stem):
            continue
        if any(parent == resolved.parent or parent in resolved.parents for parent in excluded_dirs):
            continue
        if resolved.name.startswith("."):
            continue
        found.append(resolved)

    found = sorted(set(found))
    logger.info("Discovered %d news parquet file(s) under %s", len(found), base_dir)
    return found


def _sql_path_list(files: Sequence[Path]) -> str:
    """Render a DuckDB list literal of parquet paths (POSIX separators, escaped)."""
    parts = []
    for path in files:
        p = str(path).replace("\\", "/").replace("'", "''")
        parts.append(f"'{p}'")
    return "[" + ", ".join(parts) + "]"


def filter_news_files_by_schema(
    files: Sequence[Path],
    required: Sequence[str] = ("channel_name", "message_id", "timestamp", "text"),
) -> List[Path]:
    """Keep only the parquet files that actually carry the telegram news schema.

    This protects the ingest from unrelated parquet files that happen to live in the
    project folder (e.g. this pipeline's own merged export, or candle data).
    """
    if not files:
        return []
    con = duckdb.connect()
    try:
        schema = con.execute(
            f"SELECT file_name, name FROM parquet_schema({_sql_path_list(files)})"
        ).df()
    except Exception as exc:  # pragma: no cover - fall back to the raw file list
        logger.warning("Could not inspect parquet schemas (%s); using all %d files.", exc, len(files))
        con.close()
        return list(files)
    con.close()

    by_file: Dict[str, Set[str]] = {}
    for file_name, col in zip(schema["file_name"], schema["name"]):
        by_file.setdefault(str(file_name), set()).add(str(col))

    required_set = set(required)
    kept: List[Path] = []
    dropped: List[Path] = []
    for path in files:
        cols = by_file.get(str(path).replace("\\", "/"))
        if cols is None:
            tail = "/".join(path.parts[-4:])
            for name, columns in by_file.items():
                if "/".join(Path(name).parts[-4:]) == tail:
                    cols = columns
                    break
        if cols is not None and required_set.issubset(cols):
            kept.append(path)
        else:
            dropped.append(path)

    if dropped:
        shown = ", ".join(p.name for p in dropped[:5])
        more = " ..." if len(dropped) > 5 else ""
        logger.info("Ignored %d parquet file(s) without the news schema: %s%s",
                    len(dropped), shown, more)
    return kept


def load_news(
    base_dir: Path,
    stock_dir: Path,
    output_path: Path,
    files: Optional[Sequence[Path]] = None,
) -> Tuple[pd.DataFrame, List[Path]]:
    """Read every news parquet into a single frame with Tehran-local naive timestamps.

    Returns the frame plus the resolved file list so callers can report provenance
    without rescanning the directory tree.
    """
    files = list(files) if files is not None else discover_news_files(base_dir, stock_dir, output_path)
    files = filter_news_files_by_schema(files)
    if not files:
        raise FileNotFoundError(
            f"No telegram news parquet files found under {base_dir} (excluding "
            f"{stock_dir.name}/). Expected columns: channel_name, message_id, timestamp, text. "
            "Place news parquet files under the base directory or an archive sub-folder."
        )

    con = duckdb.connect()
    query = f"""
        SELECT
            channel_name,
            message_id,
            COALESCE(bias, 'unknown')                        AS bias,
            (timestamp AT TIME ZONE '{TEHRAN_TZ}')           AS ts_tehran,
            text,
            CAST(COALESCE(views, 0) AS BIGINT)               AS views,
            CAST(COALESCE(forwards, 0) AS BIGINT)            AS forwards
        FROM read_parquet({_sql_path_list(files)}, union_by_name = true)
        WHERE text IS NOT NULL AND length(trim(text)) > 0
    """
    df = con.execute(query).df()
    con.close()

    logger.info("Loaded %d raw news rows from %d file(s)", len(df), len(files))
    return df, files


def clean_news(news_df: pd.DataFrame, dedupe_text: bool = True) -> pd.DataFrame:
    """Normalize text, drop exact source duplicates and (optionally) cross-channel copies."""
    df = news_df.copy()
    before = len(df)

    df["text_norm"] = df["text"].map(normalize_persian)
    df = df[df["text_norm"].str.len() >= 8]

    # exact duplicates of the same message inside the same channel
    df = df.drop_duplicates(subset=["channel_name", "message_id"])

    # the same wire copy is re-posted by dozens of channels -> keep the earliest one
    if dedupe_text:
        df["text_hash"] = df["text_norm"].map(lambda t: hashlib.md5(t.encode("utf-8")).hexdigest())
        df = df.sort_values("ts_tehran").drop_duplicates(subset=["text_hash"], keep="first")

    df = df.sort_values("ts_tehran").reset_index(drop=True)
    logger.info("Cleaned news: %d -> %d rows (dedupe_text=%s)", before, len(df), dedupe_text)
    return df


def filter_news_by_date(
    df: pd.DataFrame,
    since: Optional[str] = None,
    until: Optional[str] = None,
) -> pd.DataFrame:
    """Keep only the news inside the inclusive Tehran-local window [since, until].

    Date-only bounds (``YYYY-MM-DD``) include the whole day. The filter runs before
    cleaning/fingerprinting so the sentiment cache is scoped to the same window.
    Rows without a usable timestamp are dropped once a bound is given, since they
    cannot be placed inside the requested window.
    """
    if not since and not until:
        return df

    ts = pd.to_datetime(df["ts_tehran"])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_localize(None)

    lo = pd.Timestamp(since) if since else None
    hi = pd.Timestamp(until) if until else None
    if hi is not None and len(str(until).strip()) <= 10:  # date-only bound -> whole day
        hi = hi + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)

    mask = ts.notna()
    if lo is not None:
        mask &= ts >= lo
    if hi is not None:
        mask &= ts <= hi

    kept = df.loc[mask]
    logger.info(
        "News date window [%s .. %s]: kept %d of %d rows (%d outside the window).",
        since or "-inf", until or "+inf", len(kept), len(df), len(df) - len(kept),
    )
    return kept


def news_content_fingerprint(df: pd.DataFrame, model_name: str, dedupe_text: bool) -> str:
    """Content-addressed fingerprint of the cleaned news corpus.

    Derived from the normalized article text instead of file metadata: cloud-sync
    clients (OneDrive/Dropbox) rewrite mtimes and directory listings without changing
    content, which would otherwise invalidate the sentiment cache on every pass.
    """
    h = hashlib.sha1()
    h.update(model_name.encode("utf-8"))
    h.update(f"|dedupe={bool(dedupe_text)}|rows={len(df)}|".encode("utf-8"))
    h.update("\u0001".join(df["text_norm"].tolist()).encode("utf-8"))
    return h.hexdigest()


def _cache_metadata_path() -> Path:
    return NEWS_CACHE_PATH.with_suffix(".meta.json")


def _load_cached_scored(fingerprint: str) -> Tuple[Optional[pd.DataFrame], Dict[str, Any]]:
    meta_path = _cache_metadata_path()
    if not NEWS_CACHE_PATH.exists() or not meta_path.exists():
        return None, {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, {}
    if meta.get("fingerprint") != fingerprint:
        logger.info("Sentiment cache exists but is stale (fingerprint mismatch).")
        return None, {}
    df = pd.read_parquet(NEWS_CACHE_PATH)
    logger.info("Loaded %d cached category-sentiment rows from %s", len(df), NEWS_CACHE_PATH)
    return df, meta


def _save_cached_scored(
    df: pd.DataFrame,
    fingerprint: str,
    model_name: str,
    stats: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        df.to_parquet(NEWS_CACHE_PATH, index=False)
        _cache_metadata_path().write_text(
            json.dumps(
                {
                    "fingerprint": fingerprint,
                    "model_name": model_name,
                    "rows": int(len(df)),
                    "created_at": pd.Timestamp.now().isoformat(),
                    "categories": CATEGORIES,
                    "stats": stats or {},
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        logger.info("Cached %d scored rows -> %s", len(df), NEWS_CACHE_PATH)
    except Exception as exc:  # cache is best-effort only
        logger.warning("Could not write sentiment cache: %s", exc)


def prepare_news_category_sentiment(
    news_df: pd.DataFrame,
    scorer: Optional["PersianSentimentScorer"] = None,
    *,
    model_name: str = SENTIMENT_MODEL,
    scorer_factory: Optional[Any] = None,
    dedupe_text: bool = True,
    sample: Optional[int] = None,
    use_cache: bool = True,
    refresh_cache: bool = False,
    n_files: Optional[int] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Categorize + score every news item and explode it into category rows.

    Returns a long frame with one row per (news item, matched category):
        ts_tehran, category, sentiment, views, forwards, channel_name, message_id, bias

    `scorer_factory` is only invoked on a cache miss, so cached runs never load the
    transformer weights into RAM.
    """
    stats: Dict[str, Any] = {}

    # 0) clean + content-address the corpus (cleaning is cheap and must precede the
    #    fingerprint, which is derived from the normalized article text)
    df = clean_news(news_df, dedupe_text=dedupe_text)
    fingerprint = news_content_fingerprint(df, model_name, dedupe_text)
    stats["news_items_cleaned"] = int(len(df))
    stats["news_files"] = n_files
    logger.info("News corpus fingerprint: %s", fingerprint)

    if use_cache and sample is None and not refresh_cache:
        cached, meta = _load_cached_scored(fingerprint)
        if cached is not None:
            stats = dict(meta.get("stats") or {})
            stats["cache_hit"] = True
            stats["cache_created_at"] = meta.get("created_at")
            stats["cached_texts"] = int(cached["text_hash"].nunique()) if "text_hash" in cached else -1
            stats["category_rows"] = int(len(cached))
            stats["news_files"] = n_files
            stats.setdefault("news_items_scored", stats.get("news_items_cleaned"))
            return cached, stats
    stats["cache_hit"] = False

    if sample is not None and sample > 0:
        logger.info("SAMPLE MODE: restricting to %d news items (cache disabled).", sample)
        df = df.head(int(sample)).reset_index(drop=True)
    stats["news_items_scored"] = int(len(df))

    empty_cols = ["ts_tehran", "category", "sentiment", "views", "forwards",
                  "channel_name", "message_id", "bias", "text_hash"]
    if df.empty:
        return pd.DataFrame(columns=empty_cols), stats

    # --- 1) sector category assignment (deterministic lexicons on normalized text) ---
    t0 = time.time()
    df["categories"] = df["text_norm"].map(classify_categories)
    matched_mask = df["categories"].map(len) > 0
    stats["news_items_matched"] = int(matched_mask.sum())
    stats["match_ratio"] = float(matched_mask.mean())
    logger.info(
        "Categorized %d items in %.1fs -> %d matched >=1 sector (%.1f%%)",
        len(df), time.time() - t0, stats["news_items_matched"], 100 * stats["match_ratio"],
    )

    # --- 2) sentiment inference on the ORIGINAL text (batched + autocast) ---
    # NOTE: only sector-matched items survive step 3 (long_df = df[matched_mask]),
    # so the polarity of unmatched rows is never consumed by the merge, the cache
    # or the report. Scoring just the matched rows keeps the output byte-identical
    # while cutting transformer work to the ~10-15% of the corpus that matches.
    t0 = time.time()
    score_idx = df.index[matched_mask]
    n_scored = int(len(score_idx))
    df["sentiment"] = np.nan
    if n_scored:
        if scorer is None:
            if scorer_factory is None:
                raise ValueError("A scorer instance or scorer_factory is required on a cache miss.")
            scorer = scorer_factory()
        df.loc[score_idx, "sentiment"] = scorer.score(df.loc[score_idx, "text"].tolist())
    stats["scoring_seconds"] = round(time.time() - t0, 2)
    stats["news_items_scored"] = n_scored
    stats["sentiment_mean"] = float(df.loc[score_idx, "sentiment"].mean()) if n_scored else 0.0
    logger.info("Scored %d sector-matched items in %.1fs (mean polarity %.4f)",
                n_scored, stats["scoring_seconds"], stats["sentiment_mean"])

    # --- 3) explode multi-label rows into (item, category) pairs ---
    long_df = df[matched_mask].copy()
    long_df = long_df.explode("categories", ignore_index=True)
    long_df = long_df.rename(columns={"categories": "category"})
    long_df = long_df[empty_cols]
    long_df["sentiment"] = long_df["sentiment"].astype(np.float32)

    stats["category_rows"] = int(len(long_df))
    stats["category_counts"] = {cat: int((long_df["category"] == cat).sum()) for cat in CATEGORIES}
    logger.info("Category row counts: %s", stats["category_counts"])

    if sample is None and use_cache:
        _save_cached_scored(
            long_df, fingerprint, model_name,
            {k: v for k, v in stats.items() if k != "cache_hit"},
        )

    return long_df, stats


_AGG_COLUMNS = [
    "bucket_start", "category",
    "news_sentiment_mean", "news_sentiment_std", "news_sentiment_min", "news_sentiment_max",
    "news_sentiment_views_weighted",
    "news_article_count", "news_channel_count", "news_positive_ratio", "news_negative_ratio",
]


def aggregate_news_5min(long_df: pd.DataFrame, bucket_minutes: int = BUCKET_MINUTES) -> pd.DataFrame:
    """Aggregate category sentiment onto 5-minute buckets.

    News is aligned to the *next* 5-minute boundary (ceiling), so a bar labelled `t`
    only ever consumes news published at or before `t` -> no lookahead bias.
    """
    if long_df.empty:
        return pd.DataFrame(columns=_AGG_COLUMNS)

    df = long_df.copy()
    ts = pd.to_datetime(df["ts_tehran"])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_localize(None)
    step = pd.Timedelta(minutes=bucket_minutes)
    df["bucket_start"] = ts.dt.ceil(step)

    # view-weighted polarity: log1p keeps one viral post from dominating the bucket
    df["_w"] = np.log1p(df["views"].fillna(0).clip(lower=0).astype(float))
    df["_ws"] = df["sentiment"].astype(float) * df["_w"]
    df["_is_pos"] = (df["sentiment"] > 0.05).astype(float)
    df["_is_neg"] = (df["sentiment"] < -0.05).astype(float)

    out = (
        df.groupby(["bucket_start", "category"], observed=True)
        .agg(
            news_sentiment_mean=("sentiment", "mean"),
            news_sentiment_std=("sentiment", "std"),
            news_sentiment_min=("sentiment", "min"),
            news_sentiment_max=("sentiment", "max"),
            _w_sum=("_w", "sum"),
            _ws_sum=("_ws", "sum"),
            news_article_count=("sentiment", "size"),
            news_channel_count=("channel_name", "nunique"),
            news_positive_ratio=("_is_pos", "mean"),
            news_negative_ratio=("_is_neg", "mean"),
        )
        .reset_index()
    )

    out["news_sentiment_views_weighted"] = np.where(
        out["_w_sum"] > 0,
        out["_ws_sum"] / out["_w_sum"].replace(0, np.nan),
        out["news_sentiment_mean"],
    )
    out["news_sentiment_std"] = out["news_sentiment_std"].fillna(0.0)
    out = out.drop(columns=["_w_sum", "_ws_sum"])[_AGG_COLUMNS]
    out = out.sort_values(["bucket_start", "category"]).reset_index(drop=True)

    logger.info(
        "Aggregated news into %d rows across %d buckets and %d categories",
        len(out), out["bucket_start"].nunique() if len(out) else 0, out["category"].nunique() if len(out) else 0,
    )
    return out


# --------------------------------------------------------------------------------------
# 5-minute alignment + DuckDB merge + export
# --------------------------------------------------------------------------------------
FFILL_COLUMNS: List[str] = [
    "news_sentiment_mean", "news_sentiment_std", "news_sentiment_views_weighted",
    "news_sentiment_min", "news_sentiment_max", "news_positive_ratio",
    "news_negative_ratio", "news_channel_count", "news_article_count",
]
# default value used when no news has been published yet (or the ffill window expired)
FFILL_DEFAULTS: Dict[str, str] = {
    "news_sentiment_mean": "0.0",
    "news_sentiment_std": "0.0",
    "news_sentiment_views_weighted": "0.0",
    "news_sentiment_min": "0.0",
    "news_sentiment_max": "0.0",
    "news_positive_ratio": "0.0",
    "news_negative_ratio": "0.0",
    "news_channel_count": "0",
    "news_article_count": "0",
}


def configure_duckdb(con: "duckdb.DuckDBPyConnection") -> None:
    """Keep DuckDB spill files on a fast local disk and bound its resource usage.

    DuckDB defaults its `temp_directory` to the process working directory, which here
    is a OneDrive-synced folder - spilling large joins there is pathologically slow.
    """
    tmp = Path(tempfile.gettempdir()) / "duckdb_tse_project"
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        con.execute(f"PRAGMA temp_directory='{tmp.as_posix()}'")
    except Exception as exc:  # pragma: no cover - environment dependent
        logger.debug("Could not set DuckDB temp_directory: %s", exc)
    try:
        con.execute("PRAGMA preserve_insertion_order=false")
    except Exception:  # pragma: no cover
        pass


def _build_ffill_select(ffill_limit_minutes: Optional[int]) -> str:
    """Emit the forward-filled column list, optionally capping value staleness."""
    parts = []
    for col in FFILL_COLUMNS:
        default = FFILL_DEFAULTS[col]
        if ffill_limit_minutes is None:
            parts.append(f"        COALESCE({col}, {default}) AS {col}")
        else:
            parts.append(
                "        CASE WHEN last_news_ts IS NOT NULL "
                f"AND date_diff('minute', last_news_ts, ts) <= {int(ffill_limit_minutes)} "
                f"THEN COALESCE({col}, {default}) ELSE {default} END AS {col}"
            )
    return ",\n".join(parts)


def merge_and_export(
    news_bucket: pd.DataFrame,
    output_path: Path,
    stock_dir: Path,
    *,
    stock_scope: str = "news-window",
    ffill_limit_minutes: Optional[int] = None,
    bucket_minutes: int = BUCKET_MINUTES,
) -> Dict[str, Any]:
    """Join stock candles to sector-matched news sentiment and persist the result.

    Every symbol maps to exactly one sector category, so a candle only ever consumes
    the sentiment of its own sector. Missing intervals are closed with a per-symbol
    forward fill.
    """
    if news_bucket.empty:
        raise ValueError("news_bucket is empty - no sector-relevant news to merge.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    stock_glob = str(stock_dir / "*.parquet").replace("\\", "/")

    sym_cat_df = pd.DataFrame(sorted(SYMBOL_CATEGORY_MAP.items()), columns=["symbol", "category"])
    logger.info("Mapping %d tickers onto %d sector categories",
                len(sym_cat_df), sym_cat_df["category"].nunique())

    con = duckdb.connect()
    configure_duckdb(con)
    con.register("_news_bucket_df", news_bucket)
    con.register("_sym_cat_df", sym_cat_df)
    con.execute("CREATE OR REPLACE TEMP TABLE news_bucket AS SELECT * FROM _news_bucket_df")
    con.execute("CREATE OR REPLACE TEMP TABLE sym_cat AS SELECT * FROM _sym_cat_df")

    # ---- stock candle spine (optionally clamped to the news coverage window) ----
    scope_clause = ""
    if stock_scope == "news-window":
        lo = pd.Timestamp(news_bucket["bucket_start"].min())
        hi = pd.Timestamp(news_bucket["bucket_start"].max())
        scope_clause = f"AND ts >= TIMESTAMP '{lo}' AND ts <= TIMESTAMP '{hi}'"
        logger.info("Restricting stock candles to the news window [%s .. %s]", lo, hi)
    else:
        logger.info("Merging against the FULL stock history (no date clamp).")

    t_stage = time.time()
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE joined AS
        SELECT
            s.ts,
            s.symbol,
            c.category,
            s.Open, s.High, s.Low, s.Close, s.Volume, s.TradeCount,
            nb.news_sentiment_mean,
            nb.news_sentiment_std,
            nb.news_sentiment_min,
            nb.news_sentiment_max,
            nb.news_sentiment_views_weighted,
            nb.news_article_count,
            nb.news_channel_count,
            nb.news_positive_ratio,
            nb.news_negative_ratio
        FROM (
            SELECT
                CAST(DateTime AS TIMESTAMP) AS ts,
                Symbol AS symbol,
                Open, High, Low, Close, Volume, TradeCount
            FROM read_parquet('{stock_glob}', union_by_name = true)
            WHERE 1 = 1 {scope_clause}
        ) s
        INNER JOIN sym_cat c ON s.symbol = c.symbol
        LEFT JOIN news_bucket nb
               ON nb.category = c.category
              AND nb.bucket_start = s.ts
    """)

    joined_rows = con.execute("SELECT COUNT(*) FROM joined").fetchone()[0]
    logger.info("Joined spine rows: %d (%.2fs)", joined_rows, time.time() - t_stage)
    if joined_rows == 0:
        raise ValueError(
            "Merge produced 0 rows - the news window and the stock history do not overlap. "
            "Try --stock-scope all or verify the news timestamps."
        )

    # ---- per-symbol forward fill (IGNORE NULLS window functions) ----
    t_stage = time.time()
    con.execute("""
        CREATE OR REPLACE TEMP TABLE filled AS
        WITH base AS (
            SELECT
                *,
                CASE WHEN news_article_count IS NOT NULL THEN ts END AS _news_ts
            FROM joined
        )
        SELECT
            ts, symbol, category, Open, High, Low, Close, Volume, TradeCount,
            news_sentiment_mean           AS news_sentiment_mean_raw,
            news_sentiment_views_weighted AS news_sentiment_views_weighted_raw,
            news_article_count            AS news_article_count_raw,
            CASE WHEN news_article_count IS NOT NULL THEN TRUE ELSE FALSE END AS news_is_fresh,
            last_value(news_sentiment_mean IGNORE NULLS)           OVER w AS news_sentiment_mean,
            last_value(news_sentiment_std IGNORE NULLS)            OVER w AS news_sentiment_std,
            last_value(news_sentiment_views_weighted IGNORE NULLS) OVER w AS news_sentiment_views_weighted,
            last_value(news_sentiment_min IGNORE NULLS)            OVER w AS news_sentiment_min,
            last_value(news_sentiment_max IGNORE NULLS)            OVER w AS news_sentiment_max,
            last_value(news_positive_ratio IGNORE NULLS)           OVER w AS news_positive_ratio,
            last_value(news_negative_ratio IGNORE NULLS)           OVER w AS news_negative_ratio,
            last_value(news_channel_count IGNORE NULLS)            OVER w AS news_channel_count,
            last_value(news_article_count IGNORE NULLS)            OVER w AS news_article_count,
            last_value(_news_ts IGNORE NULLS)                      OVER w AS last_news_ts
        FROM base
        WINDOW w AS (
            PARTITION BY symbol
            ORDER BY ts
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        )
    """)

    ffill_select = _build_ffill_select(ffill_limit_minutes)
    con.execute(f"""
        CREATE OR REPLACE TABLE final AS
        SELECT
            ts,
            symbol,
            category,
            Open, High, Low, Close, Volume, TradeCount,
            news_is_fresh,
            CAST(date_diff('minute', last_news_ts, ts) AS INTEGER) AS minutes_since_news,
            last_news_ts,
            news_sentiment_mean_raw,
            news_sentiment_views_weighted_raw,
            news_article_count_raw,
{ffill_select}
        FROM filled
    """)
    logger.info("Forward-fill + cap: %.2fs", time.time() - t_stage)

    # ---- export ----
    t_stage = time.time()
    out_posix = str(output_path).replace("\\", "/").replace("'", "''")
    con.execute(f"""
        COPY (SELECT * FROM final ORDER BY ts, symbol)
        TO '{out_posix}' (FORMAT PARQUET, COMPRESSION ZSTD)
    """)
    logger.info("Parquet export: %.2fs", time.time() - t_stage)

    stats_row = con.execute("""
        SELECT
            COUNT(*)                                                        AS total_rows,
            COUNT(DISTINCT symbol)                                          AS n_symbols,
            COUNT(DISTINCT category)                                        AS n_categories,
            SUM(CASE WHEN news_is_fresh THEN 1 ELSE 0 END)                   AS fresh_rows,
            SUM(CASE WHEN last_news_ts IS NOT NULL THEN 1 ELSE 0 END)        AS rows_after_first_news,
            SUM(CASE WHEN news_sentiment_mean <> 0.0 THEN 1 ELSE 0 END)      AS rows_with_sentiment,
            MIN(ts)                                                         AS min_ts,
            MAX(ts)                                                         AS max_ts
        FROM final
    """).df().to_dict(orient="records")[0]

    per_category = con.execute("""
        SELECT
            category,
            symbol,
            COUNT(*)                             AS candles,
            SUM(CASE WHEN news_is_fresh THEN 1 ELSE 0 END) AS fresh_candles,
            ROUND(MIN(news_sentiment_mean), 4)   AS min_sentiment,
            ROUND(MAX(news_sentiment_mean), 4)   AS max_sentiment,
            ROUND(AVG(news_sentiment_mean), 4)   AS avg_sentiment
        FROM final
        GROUP BY category, symbol
        ORDER BY category, symbol
    """).df()

    con.close()

    stats = {
        "output_path": str(output_path),
        "stock_scope": stock_scope,
        "ffill_limit_minutes": ffill_limit_minutes,
        "bucket_minutes": bucket_minutes,
        **{k: (str(v) if isinstance(v, (pd.Timestamp, np.datetime64)) else v)
           for k, v in stats_row.items()},
        "per_symbol": per_category.to_dict(orient="records"),
    }
    stats["freshness_ratio"] = (
        float(stats_row["fresh_rows"]) / float(stats_row["total_rows"]) if stats_row["total_rows"] else 0.0
    )
    logger.info("Exported %d rows to %s", stats_row["total_rows"], output_path)
    return stats


# --------------------------------------------------------------------------------------
# Verification + orchestration
# --------------------------------------------------------------------------------------
def verify_output(output_path: Path) -> Dict[str, Any]:
    """Read the exported parquet back and run structural sanity checks."""
    con = duckdb.connect()
    path = str(output_path).replace("\\", "/")
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()]
    row = con.execute(f"""
        SELECT
            COUNT(*)                                                    AS rows,
            COUNT(DISTINCT symbol)                                      AS symbols,
            COUNT(DISTINCT category)                                    AS categories,
            SUM(CASE WHEN Close IS NULL OR Close <= 0 THEN 1 ELSE 0 END) AS bad_close,
            SUM(CASE WHEN news_sentiment_mean IS NULL THEN 1 ELSE 0 END) AS null_sentiment,
            SUM(CASE WHEN news_sentiment_mean < -1.0
                      OR news_sentiment_mean > 1.0 THEN 1 ELSE 0 END)   AS out_of_range,
            COUNT(DISTINCT ts)                                          AS buckets,
            MIN(ts)                                                     AS min_ts,
            MAX(ts)                                                     AS max_ts
        FROM read_parquet('{path}')
    """).df().to_dict(orient="records")[0]
    con.close()
    return {
        "columns": cols,
        "checks": {
            k: (str(v) if isinstance(v, (pd.Timestamp, np.datetime64)) else v)
            for k, v in row.items()
        },
    }


def run_pipeline(args) -> Dict[str, Any]:
    """Full news -> sentiment -> 5-minute merge pipeline."""
    started = time.time()
    base_dir = Path(args.base_dir)
    stock_dir = Path(args.stock_dir) if args.stock_dir else base_dir / "final_5min"
    output_path = Path(args.output)

    # 1) news ingest
    news_raw, files = load_news(base_dir, stock_dir, output_path)
    news_raw = filter_news_by_date(news_raw, getattr(args, "news_since", None),
                                   getattr(args, "news_until", None))

    # 2) categorize + score (transformer weights load only on a cache miss)
    def scorer_factory() -> PersianSentimentScorer:
        return PersianSentimentScorer(
            model_name=args.model,
            device=args.device,
            batch_size=args.batch_size,
            max_length=args.max_length,
            use_amp=not args.no_amp,
        )

    long_df, prep_stats = prepare_news_category_sentiment(
        news_raw,
        model_name=args.model,
        scorer_factory=scorer_factory,
        dedupe_text=not args.no_dedupe_text,
        sample=args.sample,
        use_cache=not args.no_cache,
        refresh_cache=args.refresh_cache,
        n_files=len(files),
    )

    # 3) 5-minute bucketing
    bucket_df = aggregate_news_5min(long_df, bucket_minutes=args.bucket_minutes)

    # 4) DuckDB merge + export
    merge_stats = merge_and_export(
        bucket_df,
        output_path,
        stock_dir,
        stock_scope=args.stock_scope,
        ffill_limit_minutes=args.ffill_limit_minutes,
        bucket_minutes=args.bucket_minutes,
    )

    # 5) verify what we wrote
    verification = verify_output(output_path)

    report = {
        "base_dir": str(base_dir),
        "stock_dir": str(stock_dir),
        "output_path": str(output_path),
        "news_model": args.model,
        "news_files": len(files),
        "news_rows_ingested": int(len(news_raw)),
        "news_date_window": {"since": args.news_since, "until": args.news_until},
        "categories": CATEGORIES,
        "prep_stats": prep_stats,
        "merge_stats": merge_stats,
        "verification": verification,
        "elapsed_seconds": round(time.time() - started, 2),
    }

    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / "news_integration_stats.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
    except OSError as exc:
        logger.warning("Could not persist stats json: %s", exc)

    print_report(report)
    return report


def print_report(report: Dict[str, Any]) -> None:
    prep = report["prep_stats"]
    merge = report["merge_stats"]
    checks = report["verification"]["checks"]

    print("\n" + "=" * 78)
    print("        TELEGRAM NEWS SENTIMENT  ->  5-MIN STOCK MERGE REPORT")
    print("=" * 78)
    print(f"News files scanned     : {report['news_files']}")
    window = report.get("news_date_window") or {}
    if window.get("since") or window.get("until"):
        print(f"News date window       : {window.get('since') or '-inf'} .. {window.get('until') or '+inf'}")
    if isinstance(report.get("news_rows_ingested"), int):
        print(f"News rows ingested     : {report['news_rows_ingested']:,}")
    print(f"Sentiment model        : {report['news_model']}")
    print(f"Cache hit              : {prep.get('cache_hit')}")
    if prep.get("cache_created_at"):
        print(f"Cache created at       : {prep['cache_created_at']}")
    scored = prep.get("news_items_scored", prep.get("news_items_cleaned"))
    print(f"News items scored      : {scored:,}" if isinstance(scored, (int, float))
          else "News items scored      : n/a")
    matched = prep.get("news_items_matched")
    ratio = prep.get("match_ratio")
    if isinstance(matched, (int, float)) and isinstance(ratio, (int, float)):
        print(f"Items matched a sector : {matched:,} ({100 * ratio:.1f}%)")
    else:
        cached_texts = prep.get("cached_texts")
        print(f"Items matched a sector : {cached_texts:,}" if isinstance(cached_texts, (int, float))
              else "Items matched a sector : n/a (cache lacks stats metadata)")
    if prep.get("scoring_seconds"):
        print(f"Scoring time           : {prep['scoring_seconds']}s "
              f"(mean polarity {prep.get('sentiment_mean', 0.0):+.4f})")
    counts = prep.get("category_counts")
    if counts:
        print("Category article counts: " + ", ".join(f"{k}={v:,}" for k, v in counts.items()))
    print("-" * 78)
    print("MERGED DATASET")
    print(f"  Output                : {merge['output_path']}")
    print(f"  Stock scope           : {merge['stock_scope']}")
    print(f"  Rows                  : {checks.get('rows', 0):,}")
    print(f"  Symbols / Categories  : {checks.get('symbols', 0)} / {checks.get('categories', 0)}")
    print(f"  Time coverage         : {checks.get('min_ts')} .. {checks.get('max_ts')}")
    print(f"  Candles w/ fresh news : {merge.get('fresh_rows', 0):,} "
          f"({100 * merge.get('freshness_ratio', 0.0):.2f}% of rows)")
    print(f"  Forward-fill cap      : {merge.get('ffill_limit_minutes') or 'none (carry indefinitely)'}")
    print(f"  Columns ({len(report['verification']['columns'])})")
    print("-" * 78)
    print("INTEGRITY CHECKS (each must be 0)")
    print(f"  invalid Close         : {checks.get('bad_close', 0)}")
    print(f"  null sentiment        : {checks.get('null_sentiment', 0)}")
    print(f"  sentiment outside [-1,1] : {checks.get('out_of_range', 0)}")
    print(f"  elapsed               : {report['elapsed_seconds']}s")
    print("=" * 78)
    print("  columns: " + ", ".join(report["verification"]["columns"]))
    print("=" * 78 + "\n")


def build_arg_parser() -> "argparse.ArgumentParser":
    import argparse

    p = argparse.ArgumentParser(
        description="Telegram news sentiment -> 5-minute TSE candle integration."
    )
    p.add_argument("--base-dir", default=str(BASE_DIR), help="TSE_Project base directory")
    p.add_argument("--stock-dir", default=None, help="Stock parquet dir (default: <base>/final_5min)")
    p.add_argument("--output", default=str(OUTPUT_PATH), help="Output parquet path")

    g = p.add_argument_group("news discovery")
    g.add_argument("--news-since", default=None, metavar="YYYY-MM-DD",
                   help="Drop news older than this date (inclusive, Tehran-local). "
                        "Useful when the archive mixes several years.")
    g.add_argument("--news-until", default=None, metavar="YYYY-MM-DD",
                   help="Drop news newer than this date (inclusive, Tehran-local)")

    g = p.add_argument_group("sentiment inference")
    g.add_argument("--model", default=SENTIMENT_MODEL, help="Hugging Face sentiment model id")
    g.add_argument("--batch-size", type=int, default=32, help="Inference batch size (32 or 64)")
    g.add_argument("--max-length", type=int, default=192, help="Tokenizer max sequence length")
    g.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"], help="Torch device")
    g.add_argument("--no-amp", action="store_true", help="Disable torch autocast during inference")
    g.add_argument("--sample", type=int, default=None,
                   help="Score only the first N news items (quick test; bypasses the cache)")
    g.add_argument("--no-dedupe-text", action="store_true",
                   help="Keep cross-channel copies of identical texts")

    g = p.add_argument_group("caching")
    g.add_argument("--no-cache", action="store_true", help="Ignore the sentiment cache")
    g.add_argument("--refresh-cache", action="store_true", help="Recompute and overwrite the cache")

    g = p.add_argument_group("merge")
    g.add_argument("--bucket-minutes", type=int, default=BUCKET_MINUTES, help="News aggregation interval")
    g.add_argument("--stock-scope", default="news-window", choices=["news-window", "all"],
                   help="'news-window' keeps only candles inside the news coverage window")
    g.add_argument("--ffill-limit-minutes", type=int, default=None,
                   help="Expire forward-filled sentiment after N minutes (default: never)")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        run_pipeline(args)
    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
