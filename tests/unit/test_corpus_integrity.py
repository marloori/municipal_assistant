"""Guard the read-only policy corpus.

Ingestion, the corpus audit and the retrieval evaluation all assume that
``data/corpus`` holds exactly the 12 verified Latentia PDFs. These tests fail
loudly when a file is edited, added or removed, instead of letting results
drift silently. The checksums in ``data/corpus.sha256`` were verified against
the Workshop 5 ``manifest.expected.json`` on 2026-11-25.
"""

import hashlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_DIR = REPO_ROOT / "data" / "corpus"
CHECKSUM_FILE = REPO_ROOT / "data" / "corpus.sha256"
EXPECTED_DOCUMENT_COUNT = 12


def read_checksums(path: Path) -> dict[str, str]:
    """Parse a ``sha256sum``-style file into ``{file name: hex digest}``.

    Each non-empty line is ``<digest><two spaces><file name>``; file names may
    contain spaces, so only the first separator is split.
    """
    checksums: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split("  ", maxsplit=1)
            checksums[name] = digest
    return checksums


def sha256_of(path: Path) -> str:
    """Return the hex SHA-256 digest of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


EXPECTED = read_checksums(CHECKSUM_FILE)


def test_corpus_contains_exactly_the_expected_files():
    assert len(EXPECTED) == EXPECTED_DOCUMENT_COUNT
    actual = {path.name for path in CORPUS_DIR.glob("*.pdf")}
    assert actual == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_corpus_file_is_unchanged(name: str):
    assert sha256_of(CORPUS_DIR / name) == EXPECTED[name]
