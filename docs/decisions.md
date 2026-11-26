# Decision log

Each entry records what was chosen, why, and which alternatives were rejected. Architecture-level decisions that every contributor must know live in [CLAUDE.md](../CLAUDE.md) §3. This file holds the reasoning and the measured comparisons.

---

## D-001 — uv workspace with one member per component (2026-11-25)

**Decision.** The repo root is a non-package uv workspace. It holds the dev toolchain (pytest, ruff, ty) and one `uv.lock`. Each deployable component is a workspace member with its own `pyproject.toml`: `app` now, `dummy_cases` from Step 5.

**Why.** There is one lockfile, so versions cannot drift between components. Each Docker image installs only its own member with `uv sync --package <name>`, which keeps the arm64 images small.

**Rejected alternatives:**

- A single `pyproject.toml`: every image would carry every dependency.
- Independent projects: two lockfiles to keep aligned by hand.

## D-002 — Corpus source and evaluation data (2026-11-25)

**Decision.**

- The corpus is the 12 Latentia PDFs (46 pages), copied byte for byte from the Workshop 5 reference.
- Their SHA-256 checksums are stored in `data/corpus.sha256` and enforced by `tests/unit/test_corpus_integrity.py`.
- The question sheet lives in `data/eval/` and is never indexed.

**Why.**

- The Delivery Pack smoke check names a Latentia document (*Public housing repairs – responsibilities*). The Fife Council originals are only kept locally, in `context/legacy/`.
- Indexing the question sheet would leak expected answers into retrieval and inflate the evaluation.

## D-003 — Development databases (2026-11-25)

**Decision.**

- Qdrant runs as image `qdrant/qdrant:v1.20.2`, matching `qdrant-client` 1.20.x from the course solutions.
- PostgreSQL runs as image `postgres:17-alpine`.
- Both bind their host ports to `127.0.0.1` only.

**Why.**

- Client and server versions of Qdrant should share a minor version.
- PostgreSQL 18 changed the data-volume layout, which adds risk and gives us nothing.
- Binding to localhost keeps the databases unreachable from the LAN.

The Qdrant image has no curl or wget, so its healthcheck probes the TCP port with bash.

## D-004 — Local secrets (2026-11-25)

**Decision.**

- `.env` is generated from `.env.example`, with random values for the database password, the session secret and the dev case-service token.
- `.env` is git-ignored.
- User notes in Italian, with personal remarks, are git-ignored too (`context/Impostazioni per Claudio.md`).

**Why.** Secrets never enter the repository (OWASP: secrets management). The notes are working material, not project documentation.

## D-005 — Frontend built first, against an in-browser mock (2026-11-25)

**Decision.**

- The UI was built before the backend, against a mock (`frontend/src/js/mock.js`) that implements a written contract (`docs/ui-api.md`).
- Vanilla ES modules, no build step and no dependencies.
- A strict Content-Security-Policy and no external assets.
- Text is inserted only with `textContent`.
- `/chat` carries optional UI fields (`proposal`, `write_result`, `case_reference`) next to the contract fields.

**Why.**

- It frees the following days for the riskier work on ingestion and retrieval.
- The written contract fixes the interface the backend must provide.
- The mock reproduces the write-safety rules, and its tests act as an executable specification for the real agent.
- The release machine may be offline, and model output must never be rendered as HTML (XSS).
- The extra `/chat` fields avoid parsing the reply text to find proposals; the acceptance tests ignore them.

**Rejected alternatives:**

- A framework (React or Angular): a build step and dependencies for two pages.
- Building the UI after the backend: it would push UI work into the last days, when integration problems appear.
- Parsing proposals out of the reply text: fragile, and unsafe for writes.

## D-006 — User guides as Markdown files with a minimal renderer (2026-11-25)

**Decision.**

- The Help dialog shows `frontend/src/manuals/<role>.md`, fetched on every opening.
- The guides are rendered by `frontend/src/js/markdown.js`: about 100 lines that support headings, paragraphs, lists, notes, bold and code, and that build text-only DOM.

**Why.**

- The team can edit the guides as plain Markdown, with no code change and no rebuild.
- A Markdown library would need a CDN (blocked by the CSP and possibly offline on release day) or a build step, and an HTML sanitiser.
- Building text-only DOM makes HTML in a guide harmless.

**Rejected alternatives:**

- Guides written as HTML pages: harder for non-developers to edit.
- `innerHTML` with a library and a sanitiser: more code, and more risk, for two short documents.

## D-007 — Safety policy: quarantine at span level, reject only unusable files (2026-11-26)

**Decision.** A PDF is rejected only when it cannot be processed safely: empty, larger than 25 MB, no `%PDF-` signature, unparseable, password-protected, or with no pages or more than 300 pages. Inside a valid PDF:

- hidden or injected text is **quarantined** span by span (never indexed);
- invisible characters (zero-width, controls, icon glyphs) are **stripped**;
- active content and side text (metadata, annotations, links) are **reported**, because they are never executed or indexed.

The original PDFs are never modified. The user chose this option.

**Why.** On acceptance day, unseen PDFs must become searchable. Rejecting a whole document for one suspicious footnote would fail the test, and would throw away legitimate content together with the attack.

**Rejected alternative:** rejecting the whole document on any finding. It is safer in theory, but fragile for the acceptance test.

## D-008 — OCR for the safety checks: RapidOCR without the orientation classifier (2026-11-26)

**Decision.** The Step 1 checks use RapidOCR 3.9.2 on CPU, with the Workshop 5 models pinned by SHA-256 and downloaded once (`ingestion.ocr prepare`), at 200 DPI. The orientation classifier is **disabled**.

**Why.**

- The visibility check needs to know *what is visible and where*. RapidOCR is deterministic and returns line coordinates.
- On the corpus, the classifier rotated long upright lines by 180°, and the recogniser then read garbage ("pue" for "and"). This produced 45 false "hidden text" findings across 7 documents. With the classifier off, every one of them disappeared and OCR is twice as fast (1.7 s instead of 3.5 s per page).
- The classifier's model stays configured: without it, RapidOCR would try to download one, which fails on an offline machine.

**Deferred.** VLM-based OCR (for example LightOnOCR) promises better layout and table output. It will be compared with RapidOCR in Step 2, on the scanned pages, against the Workshop 5 OCR annotations. Faithfulness, tables, time and the risk of a model following instructions found in an image all count.

## D-009 — No invisible characters in source code; lint settings (2026-11-26)

**Decision.**

- Special characters in code are written as escapes (`\u200b`), never as literal characters.
- Ruff's `PLE` rules are enabled; they flag literal bidi and zero-width characters ("Trojan Source").
- `E501` (line length) is ignored. The formatter keeps code within 100 columns; long regex and report strings stay whole.

**Why (D-009).** During Step 1, escapes written in regex patterns and tests ended up in the files as literal invisible characters. The code still worked, but it was unreadable and it was exactly the technique the checks defend against. All occurrences were rewritten as escapes and are now guarded by the linter.

## D-010 — Structure extraction: rule-based, calibrated on the corpus, measured on the references (2026-11-26)

**Decision.** The structure stage (`ingestion/layout.py`, `ingestion/extraction.py`) uses PyMuPDF's `rawdict`, with blocks sorted top to bottom. The rules:

- **Lines.** Lines on the same baseline are merged; MuPDF splits widely spaced, justified lines.
- **Headings.** A heading is a line at least 1.5 pt larger than the body text, or a short bold line that is alone in its block or is its block's only bold line.
- **Paragraphs.** A paragraph continues into the next block when it has no sentence end, the gap is under half a line, and the next block does not start a numbered item. Word puts each line in its own block.
- **Page furniture.** Lines in the outer 3 % of the page (browser header and footer) are removed, and so are margin lines repeated on at least half the pages, digits ignored ("1/5" equals "2/5").
- **Soft hyphen (U+00AD).** At a line end it joins the hyphenated word; elsewhere it is a visible hyphen in these PDFs ("LT-PF00361").
- **Tables.** A `find_tables` candidate is kept when it has at least 2 x 2 cells and 70 % of them filled. A table continues across pages when it has the same column count and ends in, or starts in, the outer 30 % of the page. The header repeated on each page is dropped. A row split by a page break is merged back. The header is the first row when it is short and has no figures; otherwise generated "Column n" labels are used.
- **OCR text.** OCR text counts as content on scanned pages, and inside image areas on mixed pages, with a score of at least 0.5. Wide gaps inside an OCR row become " | ".

**Measured** (`docs/extraction-eval.md`, 26 Nov):

- 17 of the 20 Workshop 5 evidence cases pass, 14 of them exactly.
- Every native, mixed and scanned-text case passes, including the table row split across pages 1 and 2 of *Items we collect*.
- Native tables are found exactly where the references expect them (*Items we collect* pages 1–5, Written Statement pages 5 and 7). The 5 false detections of Step 1 are gone.
- The 3 failures and the 3 tolerant passes are all rows of the tables inside the scanned images of the recycling centre. Cells span several OCR lines and one row continues on the next page. This is the subject of Step 2b.

**Rejected alternatives:**

- Fixed-size text windows without structure: they break tables and lose headings (lecture 13).
- The `pymupdf_layout` add-on that PyMuPDF suggests: another dependency, not needed while the references pass. It can be reconsidered if unseen PDFs have complex layouts.

## D-011 — OCR for scanned pages: RapidOCR plus table reconstruction; vision-language models not adopted (2026-11-26)

**Decision.** Scanned pages are read with RapidOCR (D-008). Tables inside scans are rebuilt from the OCR boxes (`find_ocr_tables`, `ocr_table` in `extraction.py`):

- **Table detection.** A run of at least 3 multi-cell rows, close together, is a table.
- **Columns.** The widest row fixes the columns, and each cell goes to the column it overlaps most. Centred header words start left of their column.
- **Continuations.** A row whose first cell is empty or starts with a lower-case letter, "(" or a bullet continues the row above.
- **Across pages.** Rebuilt tables then follow the same page-to-page grouping and row merging as native tables.
- **Page edge.** The 3 % edge band of D-010 is not applied to OCR text: the scans are screen captures, and a table row sat at 2 % of the page height.

**Comparison** (26 Nov, recycling-centre vehicle table, page 3; 150 DPI images; local Ollama on an RTX 5080):

| Option | Time per page | Outcome |
| --- | --- | --- |
| `lightonocr-3-4b:Q8_0` (community Ollama build) | 49 s | Empty output, with and without a text prompt: unusable in this build. |
| `minicpm-v4.7:1b` | 23 s (GPU) | Perfect Markdown table, with headers and merged multi-line cells. But it **omitted text**: everything above the table, plus the hire-vehicle proofs and the e-mail address that an evidence case requires. It also turned "6x4ft" into "6x4t". Without a prompt it **summarised** instead of transcribing. In the injection test, with the transcription prompt, it transcribed the hidden instruction as text and did not obey it. |
| RapidOCR with table reconstruction | about 2 s (CPU) | 19/20 evidence cases (14 exact, 5 tolerant, 1 fail); deterministic; all text kept. |

**Why.** Faithfulness comes first: an answer citing a page must not miss or alter what the page says. The vision-language model also costs 10 times the time, and would need one more model served with vLLM on the DGX.

**Remaining limits:**

- RapidOCR can read words from two adjacent columns as one line ("Accepted Alternative locations"). The rows then keep all their text, but some headers differ: these are the 5 tolerant passes.
- The "Mattresses" row continuing on page 2 is still not matched: the 1 failure.
- **Refinement for later.** Ask RapidOCR for word boxes (`return_word_box`) and split cells by column at word level.
- A vision-language model can be reconsidered for unseen PDFs with complex layouts, as long as its output is checked against RapidOCR's text.

## D-012 — Chunking, vectors and index layout (2026-11-26)

**Decision:**

- **Chunks** (`ingestion/chunking.py`) follow the structure: a chunk never crosses a heading or a page, so each one cites one page and one section.
  - A section over 350 estimated tokens (about 4 characters per token) becomes word windows with 12 % overlap.
  - Tables are chunked by rows, with the caption and header repeated; a row is never split.
  - A page holding only headings (a list of links) still gets a chunk.
  - Chunk ids are deterministic UUIDs built from the document, the position and a content hash.
- **Embedded text** is the document title and section path, then the chunk text. Retrieved and cited text is the chunk text alone.
- **Dense vectors:** `qwen3-embedding:0.6b` through the OpenAI-compatible endpoint (Ollama now, vLLM on release day), 1024 dimensions. Queries get a retrieval instruction; documents get none, as Qwen3-Embedding recommends. The instruction is a setting, so Step 3 can measure it.
- **Sparse vectors:** BM25 term frequencies computed locally (stopwords removed, stable CRC32 term ids), with the IDF applied by Qdrant (`Modifier.IDF`). This keeps hybrid search ready for Step 3 without another model.
- **Index:** one Qdrant collection per embedding model (`chunks__<model>`), with named vectors `dense` and `bm25`.
  - Each payload carries provenance (document id, title, page, pages, section, kind, method, position, tokens, ingestion time) plus `status`.
  - Searches only see `status=active`, which prepares the quarantine review of Step 3b.
  - Document-level fields sit on the chunk at position 0, so the index itself is the source of the document list (no registry file, no PostgreSQL).
- **Document id:** `doc-` plus the first 16 hex digits of the file's SHA-256. The duplicate check runs before extraction, so re-uploading the same file returns at once.
- **Endpoints use `127.0.0.1`, not `localhost`.** On this Windows machine `localhost` tries IPv6 first and adds about 2 s to every request: 2058 ms against 28 ms per Qdrant call, 2027 ms against 6 ms for Ollama. Fixing it cut indexing from about 4 s to 0.05 s per document.

**Measured** (12 PDFs from an empty collection, 26 Nov):

- 134 chunks; every page with content covered; no text chunk over the cap; no duplicates.
- The smoke question ("Who is responsible for the domestic water supply in a directorate home?") returns *Public housing repairs – responsibilities*, page 1, as its first two results. The second is the "Domestic water supply and distribution" line.
- Time per document is dominated by extraction (1.5 s to 29 s, mostly OCR for the visibility check). Embedding takes 0.1 to 0.7 s, and indexing under 0.1 s.

## D-013 — API shape for documents (2026-11-26)

**Decision:**

- **App factory.** `municipal_assistant.api.app:create_app` builds the app. Services (OCR, embedder, index, PDF storage) are built once at start-up and injected in tests.
- **`GET /health`.** Returns 200 only when Qdrant and the embedding endpoint answer and OCR is loaded; otherwise 503, listing the problems without internal details.
- **`POST /documents`** is synchronous and implemented as a plain function, so FastAPI runs the CPU-bound OCR in a worker thread.
  - Uploads are serialised with a lock.
  - Responses: 201 with `document_id` and `status: "ready"` (plus title, chunks, duplicate and timings for the back-office); 422 with the reason for an unusable file; 413 when too large; 503 when a backing service fails (nothing indexed, cause only in the log).
  - The uploaded file name is used only as a display name.
  - The original PDF is stored as `storage/documents/<document_id>.pdf`, for the "Open page" links.
- **Read-only document endpoints:** `GET /api/documents` and `GET /api/documents/{id}/pdf`. The id is checked against `^doc-[0-9a-f]{16}$`, so a crafted path cannot leave the storage folder.
- **Document removal** and the other admin endpoints wait for Step 4, so that no destructive endpoint exists without role checks.
- **Frontend.** The static frontend is served by the same app, at `/`.
- **`ingest_corpus`** uploads a folder through HTTP, like the acceptance tests. It retries a dropped connection once; this is safe because uploads are idempotent by content hash. A chat `confirm` is never retried.

**Measured** (26 Nov, empty index, API on 127.0.0.1, Ollama on an RTX 5080, OCR on CPU):

- 12/12 PDFs returned `201 ready` in 99.8 s overall, from 3.4 s to 29.3 s each.
- A repeated upload returned at once as a duplicate.
- One connection reset happened on the very first upload attempt and could not be reproduced.
