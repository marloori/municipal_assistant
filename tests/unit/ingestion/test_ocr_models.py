"""OCR model management: verified downloads, nothing half-written, clear errors."""

import hashlib
import io

import pymupdf
import pytest
from conftest import add_text, new_page, requires_ocr
from municipal_assistant.ingestion import ocr
from municipal_assistant.ingestion.ocr import OcrModelsMissing, prepare_models, verify_models

PAYLOAD = b"fake onnx model"


@pytest.fixture
def fake_catalogue(monkeypatch):
    digest = hashlib.sha256(PAYLOAD).hexdigest()
    monkeypatch.setattr(ocr, "MODEL_FILES", {"det": ("det/model.onnx", digest)})


def serve(payload: bytes):
    def fake_urlopen(url, timeout):
        return io.BytesIO(payload)

    return fake_urlopen


def test_missing_models_raise_with_instructions(tmp_path):
    with pytest.raises(OcrModelsMissing, match="ocr prepare"):
        verify_models(tmp_path)


def test_prepare_downloads_and_verifies(tmp_path, fake_catalogue, monkeypatch):
    monkeypatch.setattr(ocr.urllib.request, "urlopen", serve(PAYLOAD))
    prepare_models(tmp_path)
    assert verify_models(tmp_path) == {"det": tmp_path / "model.onnx"}


def test_altered_download_is_refused_and_leaves_no_file(tmp_path, fake_catalogue, monkeypatch):
    monkeypatch.setattr(ocr.urllib.request, "urlopen", serve(b"tampered bytes"))
    with pytest.raises(OcrModelsMissing, match="Hash mismatch"):
        prepare_models(tmp_path)
    assert list(tmp_path.iterdir()) == []  # neither the model nor a partial file


def test_present_models_are_not_downloaded_again(tmp_path, fake_catalogue, monkeypatch):
    (tmp_path / "model.onnx").write_bytes(PAYLOAD)

    def no_network(url, timeout):
        raise AssertionError("must not download")

    monkeypatch.setattr(ocr.urllib.request, "urlopen", no_network)
    prepare_models(tmp_path)


@requires_ocr
def test_real_ocr_reads_rendered_text_in_pdf_coordinates(rapid_ocr):
    with pymupdf.open() as document:
        page = new_page(document)
        add_text(page, 100, "Bulky uplift booking", fontsize=20)
        zoom = ocr.DEFAULT_DPI / 72
        lines = rapid_ocr.recognize(
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False), zoom
        )
    [line] = [line for line in lines if "bulky" in line.text.lower()]
    x0, y0, x1, y1 = line.bbox
    assert 60 < x0 < 90 and 75 < y0 < 100  # where the text was written, in points
