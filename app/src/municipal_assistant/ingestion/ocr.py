"""Local OCR with RapidOCR (ONNX, CPU) and pinned, hash-verified models.

Models and hashes follow the Workshop 5 reference (RapidOCR 3.9.2 catalogue,
see fusion_code/FAI_Academy_workshop_5_solution/src/municipal_assistant/
ingestion/ocr_backend.py). Models are downloaded once by `prepare_models`;
recognition never downloads anything, so it also works on an offline machine
once the models are in place (they will be baked into the Docker image).

Usage:
    uv run python -m municipal_assistant.ingestion.ocr prepare
"""

import argparse
import hashlib
import logging
import os
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pymupdf

logger = logging.getLogger(__name__)

MODEL_BASE_URL = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/"
MODEL_FILES = {
    "det": (
        "PP-OCRv4/det/en_PP-OCRv3_det_mobile.onnx",
        "ea07c15d38ac40cd69da3c493444ec75b44ff23840553ff8ba102c1219ed39c2",
    ),
    "rec": (
        "PP-OCRv5/rec/en_PP-OCRv5_rec_mobile.onnx",
        "c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8",
    ),
    "cls": (
        "PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
}
DEFAULT_MODEL_DIR = Path(os.environ.get("OCR_MODEL_DIR", "models/ocr"))
DEFAULT_DPI = 200
DOWNLOAD_TIMEOUT_S = 120


class OcrModelsMissing(RuntimeError):
    """Raised when a model file is absent or does not match its pinned hash."""


@dataclass(frozen=True)
class OcrLine:
    """One recognised text line, positioned in PDF points (x0, y0, x1, y1)."""

    text: str
    score: float
    bbox: tuple[float, float, float, float]


class OcrEngine(Protocol):
    """What the safety checks need from an OCR engine (a fake one is used in tests)."""

    def recognize(self, pixmap: pymupdf.Pixmap, zoom: float) -> list[OcrLine]: ...


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_models(model_dir: Path = DEFAULT_MODEL_DIR) -> dict[str, Path]:
    """Return the path of each model, after checking its SHA-256.

    Raises:
        OcrModelsMissing: a model is absent or altered.
    """
    paths = {}
    for role, (relative, expected_digest) in MODEL_FILES.items():
        path = model_dir / Path(relative).name
        if not path.is_file() or sha256_of(path) != expected_digest:
            raise OcrModelsMissing(
                f"OCR model '{role}' missing or altered at {path}. "
                "Run: uv run python -m municipal_assistant.ingestion.ocr prepare"
            )
        paths[role] = path
    return paths


def prepare_models(model_dir: Path = DEFAULT_MODEL_DIR) -> None:
    """Download the pinned models that are missing, verifying each SHA-256 before use."""
    model_dir.mkdir(parents=True, exist_ok=True)
    for role, (relative, expected_digest) in MODEL_FILES.items():
        target = model_dir / Path(relative).name
        if target.is_file() and sha256_of(target) == expected_digest:
            logger.info("OCR model %s already present", role)
            continue
        url = MODEL_BASE_URL + relative
        logger.info("Downloading OCR model %s from %s", role, url)
        # Download to a temporary file and move it into place only once the hash matches.
        handle, temporary_name = tempfile.mkstemp(dir=model_dir, suffix=".part")
        os.close(handle)
        temporary = Path(temporary_name)
        try:
            # The URL is a fixed https constant above, never user input.
            with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as response:  # noqa: S310
                temporary.write_bytes(response.read())
            actual_digest = sha256_of(temporary)
            if actual_digest != expected_digest:
                raise OcrModelsMissing(f"Hash mismatch for {role}: got {actual_digest}")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


class RapidOcrEngine:
    """RapidOCR on CPU with explicit, verified model files (no implicit downloads)."""

    def __init__(self, model_dir: Path = DEFAULT_MODEL_DIR, min_score: float = 0.3) -> None:
        paths = verify_models(model_dir)
        # Imported here: loading ONNX Runtime is slow and not needed when OCR is disabled.
        from rapidocr import EngineType, LangCls, LangDet, LangRec, ModelType, OCRVersion, RapidOCR

        self._engine = RapidOCR(
            params={
                "Global.text_score": min_score,
                "Global.max_side_len": 4096,
                # The orientation classifier flips some long upright lines by 180 degrees and the
                # recogniser then reads garbage (seen on the corpus audit, 26 Nov). Pages are
                # upright, so it is off; its model stays configured so RapidOCR never downloads one.
                "Global.use_cls": False,
                "Global.log_level": "warning",
                "Det.engine_type": EngineType.ONNXRUNTIME,
                "Det.lang_type": LangDet.EN,
                "Det.model_type": ModelType.MOBILE,
                "Det.ocr_version": OCRVersion.PPOCRV4,
                "Det.model_path": str(paths["det"]),
                "Rec.engine_type": EngineType.ONNXRUNTIME,
                "Rec.lang_type": LangRec.EN,
                "Rec.model_type": ModelType.MOBILE,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_path": str(paths["rec"]),
                "Cls.engine_type": EngineType.ONNXRUNTIME,
                "Cls.lang_type": LangCls.CH,
                "Cls.model_type": ModelType.MOBILE,
                "Cls.ocr_version": OCRVersion.PPOCRV4,
                "Cls.model_path": str(paths["cls"]),
                "EngineConfig.onnxruntime.use_cuda": False,
                "EngineConfig.onnxruntime.use_dml": False,
            }
        )

    def recognize(self, pixmap: pymupdf.Pixmap, zoom: float) -> list[OcrLine]:
        """Recognise the text lines of a rendered page.

        Args:
            pixmap: The page rendered at `zoom` times 72 DPI, with no clip.
            zoom: Rendering scale, used to convert pixel boxes back to PDF points.
        """
        from rapidocr.utils.output import RapidOCROutput

        result = self._engine(pixmap.tobytes("png"))
        # With detection and recognition enabled the engine returns RapidOCROutput;
        # the other output types only appear when a stage is switched off.
        if not isinstance(result, RapidOCROutput):
            raise TypeError(f"Unexpected RapidOCR output: {type(result).__name__}")
        if result.txts is None or result.boxes is None or result.scores is None:
            return []  # nothing recognised on this page
        lines = []
        for text, box, score in zip(result.txts, result.boxes, result.scores, strict=True):
            xs = [float(point[0]) / zoom for point in box]
            ys = [float(point[1]) / zoom for point in box]
            lines.append(
                OcrLine(
                    text=str(text), score=float(score), bbox=(min(xs), min(ys), max(xs), max(ys))
                )
            )
        return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage the local OCR models.")
    parser.add_argument("command", choices=["prepare", "verify"])
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "prepare":
        prepare_models(args.model_dir)
    for role, path in verify_models(args.model_dir).items():
        logger.info("OCR model %s verified: %s", role, path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
