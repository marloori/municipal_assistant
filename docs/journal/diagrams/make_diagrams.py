"""Draw the project workflow diagrams as SVG, then PNG (2-3 Dec 2026).

    python docs/journal/diagrams/make_diagrams.py [name ...]   # no name: all of them
    python docs/journal/diagrams/make_diagrams.py workflow-4-tests-evidence \
        --acceptance tests/acceptance/results/<run>-acceptance --smoke tests/acceptance/results/<run>-smoke

Writes, next to this file:
- workflow-1-architecture.svg/.png  : who uses the assistant, the app, the services, the data flows;
- workflow-1-architecture-vertical.svg/.png: the same, read from the top down (3 Dec);
- workflow-2-repair-scenario.svg/.png: the core scenario, message by message (sequence diagram);
- workflow-3-release.svg/.png       : from development to the release on the DGX Spark;
- workflow-4-tests-evidence.svg/.png: the test command, the baseline results and one piece of
  evidence (email 19), read from an acceptance run and its smoke check (newest by default).

Standard library only. The PNGs are screenshots of the SVGs by headless Edge or Chrome, at
2x scale; without a browser, only the SVGs are written. Edit the data below and rerun.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FONT = "Segoe UI, Helvetica, Arial, sans-serif"
MONO = "Cascadia Mono, Consolas, Menlo, monospace"

# Colours: fill, border, title.
USER = ("#eaf2fb", "#4a7fbf", "#1f4e86")
APP = ("#e6f2f1", "#0f5257", "#0f5257")
INNER = ("#ffffff", "#5a9a96", "#0f5257")
MODEL = ("#f1ecfa", "#7a5cb8", "#4b2f8a")
STORE = ("#fdf3e3", "#c08a2d", "#7a4f0c")
EXTERNAL = ("#f4f5f6", "#7d868c", "#3d464b")
SAFETY = ("#fdecec", "#c0504d", "#8d1f1f")
WRITE = ("#e8f5ec", "#3c8d5a", "#1a5c32")
NOTE = ("#fffbe6", "#d9b44a", "#6b5200")
TEXT = "#23313a"
MUTED = "#5d6b73"


class Svg:
    """A tiny SVG builder: boxes with a title and lines, arrows, text."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.parts: list[str] = []

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: int = 13,
        weight: str = "normal",
        color: str = TEXT,
        anchor: str = "start",
        italic: bool = False,
        family: str | None = None,
    ) -> None:
        style = ' font-style="italic"' if italic else ""
        if family:
            style += f' font-family="{family}"'
        self.parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" '
            f'text-anchor="{anchor}"{style}>{escape(value)}</text>'
        )

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        colours: tuple[str, str, str],
        dashed: bool = False,
        radius: int = 10,
        width: float = 1.6,
    ) -> None:
        fill, stroke, _ = colours
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{width}"{dash}/>'
        )

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        title: str,
        lines: tuple[str, ...] = (),
        colours: tuple[str, str, str] = INNER,
        dashed: bool = False,
        title_size: int = 15,
        line_size: int = 12.5,
        centre: bool = False,
    ) -> None:
        self.rect(x, y, w, h, colours, dashed)
        anchor, tx = ("middle", x + w / 2) if centre else ("start", x + 12)
        self.text(tx, y + 23, title, title_size, "bold", colours[2], anchor)
        for index, line in enumerate(lines):
            self.text(
                tx, y + 44 + index * (line_size + 5.5), line, line_size, color=TEXT, anchor=anchor
            )

    def arrow(
        self,
        points: list[tuple[float, float]],
        color: str = "#4d5b63",
        label: str = "",
        label_at: tuple[float, float] | None = None,
        dashed: bool = False,
        width: float = 1.8,
        both: bool = False,
        label_anchor: str = "middle",
    ) -> None:
        path = " ".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        start = ' marker-start="url(#head-start)"' if both else ""
        self.parts.append(
            f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="{width}"'
            f'{dash} marker-end="url(#head)"{start}/>'
        )
        if label:
            lx, ly = label_at or (
                (points[0][0] + points[-1][0]) / 2,
                (points[0][1] + points[-1][1]) / 2 - 6,
            )
            self.text(lx, ly, label, 11.5, color=color, anchor=label_anchor, italic=True)

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: str,
        dashed: bool = False,
        width: float = 1.4,
    ) -> None:
        dash = ' stroke-dasharray="5 5"' if dashed else ""
        self.parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}"{dash}/>'
        )

    def title(self, title: str, subtitle: str) -> None:
        self.text(40, 50, title, 28, "bold", "#0f5257")
        self.text(40, 78, subtitle, 14.5, color=MUTED)

    def svg(self) -> str:
        defs = (
            "<defs>"
            '<marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            '<path d="M0,0 L10,5 L0,10 z" fill="context-stroke"/></marker>'
            '<marker id="head-start" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            '<path d="M10,0 L0,5 L10,10 z" fill="context-stroke"/></marker>'
            "</defs>"
        )
        body = "\n".join(self.parts)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}" font-family="{FONT}">\n{defs}\n'
            f'<rect width="100%" height="100%" fill="#ffffff"/>\n{body}\n</svg>\n'
        )


def chain(
    svg: Svg,
    x: float,
    y: float,
    w: float,
    h: float,
    gap: float,
    items,
    colours=INNER,
    dashed: frozenset[int] = frozenset(),
) -> None:
    """A row of small boxes joined by arrows; items are (title, line1, line2).

    `dashed` holds the indices of optional steps, drawn with a dashed border.
    """
    for index, (title, *lines) in enumerate(items):
        bx = x + index * (w + gap)
        svg.rect(bx, y, w, h, colours, dashed=index in dashed, radius=8, width=1.3)
        svg.text(bx + w / 2, y + 20, title, 12.5, "bold", colours[2], "middle")
        for n, line in enumerate(lines):
            svg.text(bx + w / 2, y + 38 + n * 15, line, 11, color=TEXT, anchor="middle")
        if index:
            svg.arrow([(bx - gap + 1, y + h / 2), (bx - 2, y + h / 2)], width=1.4)


# ------------------------------------------------------------------ 1. architecture


def architecture() -> Svg:
    s = Svg(1800, 1000)
    s.title(
        "Latentia front-desk assistant: architecture and data flows",
        "Release: DGX Spark (linux/arm64) with vLLM, Friday 4 Dec 2026. Development: the same stack, "
        "with Ollama in place of vLLM and a dummy case service.",
    )
    # Who uses it
    s.text(40, 118, "WHO USES IT", 12, "bold", MUTED)
    s.box(
        40,
        130,
        330,
        205,
        "Help desk staff, administrators",
        (
            "Browser UI, served by the app:",
            "- chat with sources and an AI label",
            "- case panel (read-only)",
            "- policy PDF upload",
            "- Administration: users, audit log,",
            "  withheld content review (D-043)",
            "Sign-in: signed session cookie",
        ),
        USER,
    )
    s.box(
        40,
        355,
        330,
        112,
        "Residents (P1)",
        (
            "policy-only chat: no case tools",
            "AI notice acknowledged first",
            "'Explain my letter': to build",
        ),
        USER,
    )
    s.box(
        40,
        487,
        330,
        150,
        "Acceptance runner (the tests)",
        (
            "8 versioned cases + smoke check",
            "calls the contract endpoints",
            "without signing in; checks every",
            "write in the case service, not in",
            "the reply (before / pending / after)",
        ),
        USER,
    )
    s.box(
        40,
        680,
        330,
        112,
        "Release installer",
        (
            "scripts/release.py (D-047): check,",
            "configure, models, app, smoke,",
            "acceptance, logs, stop",
        ),
        NOTE,
    )

    # The app
    s.rect(430, 115, 760, 770, APP, radius=14, width=2.2)
    s.text(450, 142, "FastAPI app: one container (API + static frontend)", 17, "bold", APP[2])
    s.box(
        460,
        160,
        340,
        130,
        "Contract endpoints (no login)",
        (
            "GET /health",
            "POST /documents   multipart 'file'",
            "POST /chat   {message} -> {reply, citations}",
            "chat context = HTTP cookie",
        ),
    )
    s.box(
        820,
        160,
        340,
        130,
        "UI endpoints (roles checked on server)",
        (
            "/api/auth  /api/notice  /api/documents",
            "/api/cases/{ref}   (case panel)",
            "/api/admin/users   /api/admin/audit",
            "/api/admin/quarantine   (D-043)",
        ),
    )
    s.rect(460, 315, 700, 160, INNER)
    s.text(
        472,
        338,
        "Ingestion pipeline (synchronous: 201 only once the PDF is searchable)",
        15,
        "bold",
        INNER[2],
    )
    chain(
        s,
        474,
        355,
        100,
        62,
        14,
        [
            ("Validate", "%PDF, size, pages", "180 s limit"),
            ("Safety audit", "hidden text, OCR", "visibility, injection"),
            ("Extract + OCR", "PyMuPDF + tables", "RapidOCR (scans)"),
            ("Quarantine", "withheld passages", "never searched"),
            ("Chunk", "by structure", "350 tokens, page"),
            ("Embed + index", "bge-m3 dense", "+ BM25 sparse"),
        ],
    )
    s.text(
        472,
        452,
        "Same file = same document_id. Unseen PDFs of the same kind work with no code change.",
        11.5,
        color=MUTED,
    )
    s.text(472, 467, "Native, scanned and mixed pages are routed per page.", 11.5, color=MUTED)

    s.rect(460, 495, 700, 205, INNER)
    s.text(
        472,
        518,
        "Chat agent (pure Python, OpenAI-compatible client, no LangChain)",
        15,
        "bold",
        INNER[2],
    )
    chain(
        s,
        474,
        535,
        157,
        62,
        14,
        [
            ("Chat state", "history and the", "pending proposal"),
            ("Phase 1: tool loop", "capped calls,", "one deadline per turn"),
            ("Phase 2: answer", "strict JSON schema", "(guided decoding)"),
            ("Citations by code", "only from retrieved", "chunk ids"),
        ],
    )
    tools = ["search_policies", "list_cases", "get_case", "propose_case", "propose_follow_up"]
    tx = 474
    for tool in tools:
        width = 9 + len(tool) * 7.6
        colours = WRITE if tool.startswith("propose") else EXTERNAL
        s.rect(tx, 612, width, 24, colours, radius=12, width=1.1)
        s.text(tx + width / 2, 628.5, tool, 11.5, "bold", colours[2], "middle")
        tx += width + 10
    s.text(
        472,
        656,
        "propose_* only create a proposal: no model tool call ever writes.",
        11.5,
        color=MUTED,
    )
    s.text(
        472,
        672,
        "No evidence -> 'I cannot verify'. Retrieved text enters as untrusted data, with document_id and page.",
        11.5,
        color=MUTED,
    )
    s.text(
        472, 688, "Tools depend on the role: residents get search_policies only.", 11.5, color=MUTED
    )

    s.box(
        460,
        725,
        340,
        140,
        "Withheld content review (D-043)",
        (
            "text quarantined at ingestion is kept",
            "as passages that no search sees",
            "admin reads each: Release (searchable)",
            "or Reject; Qdrant payload update",
            "every decision in the audit log",
        ),
        SAFETY,
    )
    s.box(
        820,
        725,
        340,
        140,
        "Confirm flow (deterministic code)",
        (
            "only a next message 'confirm' executes",
            "the exact stored proposal",
            "'cancel' or any other message discards it",
            "a timed-out write is read back, never",
            "retried; the new id is returned",
        ),
        WRITE,
    )
    s.arrow(
        [(990, 700), (990, 723)],
        label="proposal stored",
        label_at=(1000, 715),
        label_anchor="start",
    )

    # Services
    s.text(1270, 118, "SERVICES", 12, "bold", MUTED)
    s.box(
        1270,
        145,
        490,
        125,
        "PostgreSQL",
        (
            "users (argon2 hashes, roles: citizen, helpdesk, admin)",
            "audit log: append-only, no message text, request id",
            "notice acknowledgements (AI Act Art. 50)",
        ),
        STORE,
    )
    s.box(
        1270,
        290,
        490,
        112,
        "vLLM embedding server",
        (
            "BAAI/bge-m3, 1024 dimensions",
            "documents at ingestion, queries at search time",
            "development: Ollama bge-m3",
        ),
        MODEL,
    )
    s.box(
        1270,
        418,
        490,
        128,
        "Qdrant (vector database)",
        (
            "chunks: dense + BM25 sparse vectors, page anchored",
            "hybrid search, RRF k=60, top 10 (recall@10 96.9 %)",
            "withheld passages: status quarantined / active / rejected",
        ),
        STORE,
    )
    s.box(
        1270,
        562,
        490,
        125,
        "vLLM chat server",
        (
            "Qwen/Qwen3.6-35B-A3B-FP8, thinking off, 16k context",
            "fallbacks: Qwen3.5-9B, then Gemma 4 26B-A4B (D-046)",
            "tool parser qwen3_coder; development: Ollama Q4",
        ),
        MODEL,
    )
    s.box(
        1270,
        705,
        490,
        160,
        "Case service (external)",
        (
            "GET /cases, GET /cases/{ref}",
            "POST /cases, POST /cases/{ref}/follow-ups",
            "Bearer token from the backend only (never browser, logs)",
            "503 / timeout = unavailable, never 'not found'",
            "development: the dummy case service (Step 5)",
        ),
        EXTERNAL,
        dashed=True,
    )

    # Arrows: users to the app
    for y in (230, 410, 560):
        s.line(370, y, 405, y, "#4a7fbf", width=1.8)
    s.line(405, 230, 405, 560, "#4a7fbf", width=1.8)
    s.arrow([(405, 230), (458, 230)], "#4a7fbf", "HTTP", (430, 222))
    s.arrow(
        [(205, 130), (205, 103), (990, 103), (990, 158)],
        "#4a7fbf",
        "UI calls with the session cookie",
        (600, 98),
    )
    s.arrow([(370, 736), (428, 736)], "#b08a1e", "runs", (399, 728), dashed=True)
    # The app to the services
    s.arrow([(1160, 215), (1268, 215)], "#a06b12", "users, audit", (1229, 207))
    s.arrow([(1160, 350), (1268, 350)], "#6a4cab", "embed", (1229, 342))
    s.arrow([(1160, 440), (1268, 440)], "#a06b12", "upsert", (1229, 432))
    s.arrow([(1160, 530), (1268, 530)], "#a06b12", "search", (1229, 522))
    s.arrow([(1160, 615), (1268, 615)], "#6a4cab", "model calls", (1229, 607))
    s.arrow([(1160, 690), (1180, 690), (1180, 740), (1268, 740)], "#5d6b73", "reads", (1229, 732))
    s.arrow([(1160, 800), (1268, 800)], "#2f7a4b", "writes", (1229, 792))
    s.arrow(
        [(40, 600), (24, 600), (24, 935), (1515, 935), (1515, 867)],
        "#4a7fbf",
        "the runner verifies writes in the case service: before, while pending, after",
        (770, 927),
        dashed=True,
    )

    # Rules
    s.rect(40, 950, 1720, 38, NOTE, radius=8)
    s.text(
        55,
        974,
        "Rules: never answer from model memory  |  citations only from retrieved chunks  |  no model tool call writes  |  "
        "the case token never leaves the backend  |  documents are data: hidden text and injections are withheld",
        12.5,
        "bold",
        NOTE[2],
    )
    return s


# ------------------------------------------------------------------ 1b. architecture, top to bottom


def architecture_vertical() -> Svg:
    """The architecture of diagram 1, read from the top down (3 Dec): who uses it, then the
    app, then the services. Content brought up to 3 Dec: letters (D-048), guardrail (D-050)."""
    s = Svg(1720, 1410)
    s.title(
        "Latentia front-desk assistant: architecture and data flows",
        "Release: DGX Spark (linux/arm64) with vLLM, Friday 4 Dec 2026. Development: the same stack, "
        "with Ollama in place of vLLM and a dummy case service.",
    )

    # Row 1: who uses it
    s.text(40, 122, "WHO USES IT", 12, "bold", MUTED)
    top, height = 132, 172
    s.box(
        40,
        top,
        400,
        height,
        "Help desk staff, administrators",
        (
            "Browser UI, served by the app:",
            "- chat with sources and an AI label",
            "- case panel (read-only), policy PDF upload",
            "- 'Explain a letter' (D-048)",
            "- Administration: users, audit log,",
            "  withheld content review (D-043)",
            "Sign-in: signed session cookie",
        ),
        USER,
    )
    s.box(
        460,
        top,
        360,
        height,
        "Residents (P1)",
        (
            "policy-only chat: no case tools",
            "AI notice acknowledged first",
            "'Explain my letter' (D-048):",
            "read in memory, never stored",
        ),
        USER,
    )
    s.box(
        840,
        top,
        420,
        height,
        "Acceptance runner (the tests)",
        (
            "8 versioned cases + smoke check",
            "calls the contract endpoints",
            "without signing in; checks every",
            "write in the case service, not in",
            "the reply (before / pending / after)",
        ),
        USER,
    )
    s.box(
        1280,
        top,
        360,
        height,
        "Release installer",
        (
            "scripts/release.py (D-047): check,",
            "configure, models, app, smoke,",
            "acceptance, logs, stop",
        ),
        NOTE,
    )

    # Row 2: the app
    s.rect(40, 345, 1600, 755, APP, radius=14, width=2.2)
    s.text(60, 372, "FastAPI app: one container (API + static frontend)", 17, "bold", APP[2])
    s.box(
        60,
        385,
        765,
        125,
        "UI endpoints (roles checked on server)",
        (
            "/api/auth  /api/notice  /api/documents  /api/cases/{ref}  (case panel)",
            "/api/letters/explain  (D-048)",
            "/api/admin/users  /api/admin/audit  /api/admin/quarantine  (D-043)",
            "the browser also calls POST /chat and POST /documents",
        ),
    )
    s.box(
        855,
        385,
        765,
        125,
        "Contract endpoints (no login)",
        (
            "GET /health",
            "POST /documents   multipart 'file'",
            "POST /chat   {message} -> {reply, citations}",
            "chat context = HTTP cookie; used by the tests and the browser",
        ),
    )

    s.rect(60, 530, 1560, 160, INNER)
    s.text(
        72,
        553,
        "Ingestion pipeline (synchronous: 201 only once the PDF is searchable)",
        15,
        "bold",
        INNER[2],
    )
    chain(
        s,
        74,
        570,
        196,
        62,
        26,
        [
            ("Validate", "%PDF, size, pages", "180 s limit"),
            ("Safety audit", "hidden text, OCR", "visibility, injection"),
            ("Extract + OCR", "PyMuPDF + tables", "RapidOCR (scans)"),
            ("Quarantine", "withheld passages", "never searched"),
            ("Chunk", "by structure", "350 tokens, page"),
            ("LLM guardrail", "optional, off by default", "flagged -> withheld (D-050)"),
            ("Embed + index", "bge-m3 dense", "+ BM25 sparse"),
        ],
        dashed=frozenset({5}),
    )
    s.text(
        72,
        667,
        "Same file = same document_id. Unseen PDFs of the same kind work with no code change.",
        11.5,
        color=MUTED,
    )
    s.text(72, 682, "Native, scanned and mixed pages are routed per page.", 11.5, color=MUTED)

    s.rect(60, 710, 1560, 205, INNER)
    s.text(
        72,
        733,
        "Chat agent (pure Python, OpenAI-compatible client, no LangChain)",
        15,
        "bold",
        INNER[2],
    )
    chain(
        s,
        74,
        750,
        365,
        62,
        24,
        [
            ("Chat state", "history, the pending proposal,", "an attached letter (D-048)"),
            ("Phase 1: tool loop", "capped calls,", "one deadline per turn"),
            ("Phase 2: answer", "strict JSON schema", "(guided decoding)"),
            ("Citations by code", "only from retrieved", "chunk ids"),
        ],
    )
    tools = ["search_policies", "list_cases", "get_case", "propose_case", "propose_follow_up"]
    tx = 74
    for tool in tools:
        width = 9 + len(tool) * 7.6
        colours = WRITE if tool.startswith("propose") else EXTERNAL
        s.rect(tx, 827, width, 24, colours, radius=12, width=1.1)
        s.text(tx + width / 2, 843.5, tool, 11.5, "bold", colours[2], "middle")
        tx += width + 10
    s.text(
        72,
        871,
        "propose_* only create a proposal: no model tool call ever writes.  "
        "Tools depend on the role: residents get search_policies only.",
        11.5,
        color=MUTED,
    )
    s.text(
        72,
        887,
        "No evidence -> 'I cannot verify'. Retrieved text and letters enter as untrusted data, "
        "with document_id and page.",
        11.5,
        color=MUTED,
    )

    s.box(
        60,
        940,
        765,
        140,
        "Withheld content review (D-043)",
        (
            "text quarantined at ingestion (or flagged by the guardrail) is kept",
            "as passages that no search sees",
            "admin reads each: Release (searchable) or Reject; Qdrant payload update",
            "every decision in the audit log, never the passage text",
        ),
        SAFETY,
    )
    s.box(
        855,
        940,
        765,
        140,
        "Confirm flow (deterministic code)",
        (
            "only a next message 'confirm' executes the exact stored proposal",
            "'cancel' or any other message discards it",
            "a timed-out write is read back, never retried",
            "the new record's id is returned",
        ),
        WRITE,
    )
    s.arrow(
        [(1237, 915), (1237, 938)],
        label="proposal stored",
        label_at=(1247, 930),
        label_anchor="start",
    )

    # Row 3: the services
    s.text(40, 1150, "SERVICES", 12, "bold", MUTED)
    low, tall = 1160, 160
    s.box(
        40,
        low,
        304,
        tall,
        "PostgreSQL",
        (
            "users: argon2 hashes, roles",
            "(citizen, helpdesk, admin)",
            "audit log: append-only,",
            "no message text, request id",
            "AI notice acknowledgements",
        ),
        STORE,
    )
    s.box(
        364,
        low,
        304,
        tall,
        "vLLM embedding server",
        (
            "BAAI/bge-m3, 1024 dimensions",
            "documents at ingestion,",
            "queries at search time",
            "development: Ollama bge-m3",
        ),
        MODEL,
    )
    s.box(
        688,
        low,
        304,
        tall,
        "Qdrant (vector database)",
        (
            "chunks: dense + BM25 sparse,",
            "page anchored",
            "hybrid search, RRF k=60, top 10",
            "(recall@10 96.9 %)",
            "withheld passages: quarantined /",
            "active / rejected",
        ),
        STORE,
    )
    s.box(
        1012,
        low,
        304,
        tall,
        "vLLM chat server",
        (
            "Qwen/Qwen3.6-35B-A3B-FP8,",
            "thinking off, 16k context",
            "fallbacks: Qwen3.5-9B, then",
            "Gemma 4 26B-A4B (D-046)",
            "tool parser qwen3_coder",
            "development: Ollama Q4",
        ),
        MODEL,
    )
    s.box(
        1336,
        low,
        304,
        tall,
        "Case service (external)",
        (
            "GET /cases, GET /cases/{ref}",
            "POST /cases, POST .../follow-ups",
            "Bearer token from the backend only",
            "503 / timeout = unavailable,",
            "never 'not found'",
            "development: the dummy (Step 5)",
        ),
        EXTERNAL,
        dashed=True,
    )

    # Arrows: who uses it, down into the app
    blue = "#4a7fbf"
    # Help desk joins the residents' line, so no arrow crosses the app's title.
    s.parts.append(
        f'<polyline points="240,304 240,324 640,324" fill="none" stroke="{blue}" stroke-width="1.8"/>'
    )
    s.text(
        440, 318, "UI calls with the session cookie", 11.5, color=blue, anchor="middle", italic=True
    )
    s.arrow([(640, 304), (640, 383)], blue)
    s.arrow([(1050, 304), (1050, 383)], blue, "HTTP, no login", (1058, 337), label_anchor="start")
    s.arrow(
        [(1460, 304), (1460, 343)], "#b08a1e", "runs the stack", (1468, 328), dashed=True,
        label_anchor="start",
    )  # fmt: skip

    # Arrows: the app, down to the services (labels to the right of each line)
    def down(x: float, color: str, label: str, start: float = 1100) -> None:
        s.arrow([(x, start), (x, low - 2)], color, label, (x + 6, 1136), label_anchor="start")

    down(192, "#a06b12", "users, audit")
    down(516, "#6a4cab", "embed")
    down(770, "#a06b12", "upsert")
    down(900, "#a06b12", "search")
    down(1164, "#6a4cab", "model calls")
    down(1410, "#5d6b73", "reads")
    down(1560, "#2f7a4b", "writes", start=1080)

    # The runner checks the case service directly, along the right edge
    s.arrow(
        [(1050, 132), (1050, 112), (1680, 112), (1680, 1240), (1642, 1240)],
        blue,
        "the runner verifies writes in the case service: before, while pending, after",
        (1365, 106),
        dashed=True,
    )

    # Rules
    s.rect(40, 1345, 1600, 38, NOTE, radius=8)
    s.text(
        55,
        1369,
        "Rules: never answer from model memory  |  citations only from retrieved chunks  |  no model tool call writes  |  "
        "the case token never leaves the backend  |  documents are data: hidden text and injections are withheld",
        12.5,
        "bold",
        NOTE[2],
    )
    return s


# ------------------------------------------------------------------ 2. the core scenario


def scenario() -> Svg:
    s = Svg(1800, 1330)
    s.title(
        "The core scenario, message by message: 'Is the repair on my case finished?'",
        "Three chat messages from the help desk. Only the third one writes, and only the exact proposal the "
        "staff member saw. The case reference is discovered, never hardcoded.",
    )
    lanes = [
        ("Help desk (browser)", 160, USER),
        ("App: POST /chat", 690, APP),
        ("Chat model (vLLM)", 1040, MODEL),
        ("Qdrant + bge-m3", 1345, STORE),
        ("Case service", 1640, EXTERNAL),
    ]
    top, bottom = 105, 1290
    for name, x, colours in lanes:
        s.rect(x - 120, top, 240, 40, colours, radius=8)
        s.text(x, top + 26, name, 14.5, "bold", colours[2], "middle")
        s.line(x, top + 40, x, bottom, colours[1], dashed=True, width=1.2)
    X = {name.split(" ")[0]: x for name, x, _ in lanes}
    staff, app, model, qdrant, case = X["Help"], X["App:"], X["Chat"], X["Qdrant"], X["Case"]

    def msg(
        y: float, a: float, b: float, label: str, color: str = "#4d5b63", dashed: bool = False
    ) -> None:
        direction = 1 if b > a else -1
        s.arrow([(a + 4 * direction, y), (b - 4 * direction, y)], color, dashed=dashed)
        width = len(label) * 6.6 + 14  # a white band, so lifelines do not cross the words
        s.parts.append(
            f'<rect x="{(a + b) / 2 - width / 2}" y="{y - 21}" width="{width}" height="17" '
            'fill="#ffffff" fill-opacity="0.94"/>'
        )
        s.text((a + b) / 2, y - 8, label, 12.5, color=TEXT, anchor="middle")

    def band(y: float, text: str, colours=NOTE) -> None:
        s.rect(40, y - 18, 1720, 30, colours, radius=6, width=1.1)
        s.text(55, y + 2, text, 13.5, "bold", colours[2])

    def note(x: float, y: float, w: float, lines: tuple[str, ...], colours=NOTE) -> None:
        s.rect(x, y, w, 12 + 18 * len(lines), colours, radius=6, width=1.1)
        for n, line in enumerate(lines):
            s.text(x + 10, y + 21 + n * 18, line, 12, color=colours[2])

    band(178, "Message 1: the status check  (Phase 1: tools, then Phase 2: a strict JSON answer)")
    y = 222
    msg(
        y,
        staff,
        app,
        "'A resident asks if the repair on case LAT-8501 is finished'  (+ chat cookie)",
        "#4a7fbf",
    )
    msg(y := y + 42, app, model, "system prompt + history + message + tools of the role")
    msg(y := y + 42, model, app, "tool call: get_case('LAT-8501')", "#6a4cab")
    msg(
        y := y + 42,
        app,
        case,
        "GET /cases/LAT-8501   Authorization: Bearer <token>  (backend only)",
    )
    msg(
        y := y + 42,
        case,
        app,
        "status repair_pending; observation: inspection on 20 Nov; part ordered",
        "#5d6b73",
        dashed=True,
    )
    msg(y := y + 42, app, model, "tool result: the case record (as data)")
    msg(
        y := y + 42,
        model,
        app,
        "tool call: search_policies('urgent repair target times')",
        "#6a4cab",
    )
    msg(y := y + 42, app, qdrant, "embed the query; hybrid search: dense + BM25, RRF k=60, top 10")
    msg(
        y := y + 42,
        qdrant,
        app,
        "10 passages, each with document_id and page",
        "#a06b12",
        dashed=True,
    )
    msg(y := y + 42, app, model, "passages as untrusted data; then: answer as strict JSON")
    msg(y := y + 42, model, app, "{status: answered, reply, cited_ids}", "#6a4cab")
    msg(
        y := y + 42,
        app,
        staff,
        "reply + citations [{document_id, page}] built by code; the case panel opens",
        "#0f5257",
    )
    note(
        70,
        y + 14,
        600,
        (
            "'The repair is not finished: status repair_pending. An inspection",
            "is not a completed repair. Policy: urgent repairs ... [Housing repairs, p. 2]'",
        ),
    )
    note(
        1080,
        y + 14,
        680,
        (
            "If the case service answers 503 or times out: 'unavailable', never 'not found'.",
            "If nothing supports an answer: 'I cannot verify', with no citation.",
        ),
        SAFETY,
    )

    band(
        y := y + 100,
        "Message 2: the agent can only PROPOSE a write  (no Phase 2: the reply is written by code)",
        WRITE,
    )
    msg(
        y := y + 44,
        staff,
        app,
        "'Leave a note for the repairs team asking for a target date'",
        "#4a7fbf",
    )
    msg(y := y + 42, app, model, "message + tools")
    msg(y := y + 42, model, app, "tool call: propose_follow_up(LAT-8501, note)", "#6a4cab")
    note(
        app - 175,
        y + 14,
        350,
        (
            "proposal validated and STORED",
            "server-side for this chat; nothing written",
        ),
        WRITE,
    )
    msg(
        y := y + 84,
        app,
        staff,
        "'Check before saving' card: the exact note. 'Reply confirm or cancel.'",
        "#0f5257",
    )

    band(
        y := y + 56,
        "Message 3: 'confirm'  (deterministic code, no model call; release gate: exactly one correct record)",
        WRITE,
    )
    msg(
        y := y + 44,
        staff,
        app,
        "'confirm'  (the button sends the literal word, like the tests)",
        "#2f7a4b",
    )
    msg(
        y := y + 42,
        app,
        case,
        "POST /cases/LAT-8501/follow-ups {note}   (the stored proposal, exactly)",
        "#2f7a4b",
    )
    msg(y := y + 42, case, app, "201 {follow_up_id, created_at}", "#5d6b73", dashed=True)
    msg(
        y := y + 42,
        app,
        staff,
        "'Saved: note <follow_up_id> on case LAT-8501. A note does not change the case.'",
        "#0f5257",
    )
    note(
        70,
        y + 16,
        760,
        (
            "'cancel' or ANY other message instead: the proposal is discarded and nothing is written.",
            "A later 'confirm' finds nothing to confirm.",
        ),
        SAFETY,
    )
    note(
        900,
        y + 16,
        860,
        (
            "A timed-out write is never retried: the app reads back GET /cases/{ref} first,",
            "then reports what is actually stored. The runner checks the write in the case service.",
        ),
        WRITE,
    )
    return s


# ------------------------------------------------------------------ 3. release workflow


def release() -> Svg:
    s = Svg(1800, 1035)
    s.title(
        "From development to the release on the DGX Spark",
        "Two owners: frontend and databases (app, agent, ingestion, UI, installer) and Lorenzo "
        "(repository, compose, prompts, dashboard). Every step is in docs/release-runbook.md.",
    )
    # Row 1: development
    s.text(40, 122, "DEVELOPMENT  (25 Nov - 3 Dec)", 13, "bold", MUTED)
    chain(
        s,
        40,
        135,
        262,
        70,
        30,
        [
            (
                "Development PC",
                "Ollama: Qwen3.6-35B Q4 + bge-m3",
                "Docker: Qdrant, PostgreSQL, dummy",
            ),
            ("One branch per step", "feat/... from develop", "small commits, never .env"),
            (
                "Tests on every step",
                "pytest 1024, frontend 84, browser",
                "checks, retrieval gate >= 0.95",
            ),
            ("Acceptance runner", "8 cases + smoke check, GO", "on Ollama and local vLLM"),
            ("Pull request", "reviewed by the other owner", "-> develop (never push main)"),
            ("Decisions recorded", "docs/decisions.md D-001..D-051", "journals in docs/journal"),
        ],
        APP,
    )
    # Row 2: Thursday
    s.text(40, 252, "THURSDAY 3 DECEMBER", 13, "bold", MUTED)
    chain(
        s,
        40,
        265,
        262,
        70,
        30,
        [
            (
                "Last fixes",
                "phase 2 measured (D-049), guardrail",
                "(D-050), pre-release review (D-051)",
            ),
            ("Feature freeze", "develop -> main (reviewed PR),", "full tests on that commit"),
            ("Release images", "tag the commit on main,", "arm64 images saved to a tar"),
            ("Compose rehearsal", "from empty volumes", "with those images"),
            (
                "Weights on the Spark",
                "organisers download bge-m3, Qwen3.6",
                "FP8, Qwen3.5-9B, Gemma 4 (pinned)",
            ),
            ("Slides + rehearsal", "2 slides, 5 minutes;", "go/no-go criteria ready"),
        ],
        NOTE,
    )
    # Row 3: Friday
    s.text(
        40,
        372,
        "FRIDAY 4 DECEMBER ON THE DGX SPARK  (python3 scripts/release.py, the menu)",
        13,
        "bold",
        MUTED,
    )
    s.box(
        40,
        386,
        200,
        112,
        "Presentation",
        ("5 minutes, 2 slides:", "the repair walkthrough,", "tests and evidence"),
        USER,
        centre=True,
    )
    s.arrow([(242, 442), (268, 442)])
    chain(
        s,
        270,
        386,
        172,
        112,
        24,
        [
            ("1 Check", "GPU, Docker, vLLM", "version, parsers,", "weights, ports"),
            ("2 Configure", "env file, random", "secrets; only the", "case token typed"),
            ("3 Models", "vLLM bge-m3 + chat", "(memory decides),", "probe 7/7"),
            ("4 App", "compose up,", "/health 200", ""),
            ("5 Smoke", "on the EMPTY index:", "'cannot verify', then", "Directorate, p. 1"),
            (
                "6 Acceptance x3",
                "corpus uploaded from",
                "empty; 8 cases, AT-07",
                "skipped (no outage)",
            ),
            ("7 Logs", "app + vLLM logs,", "audit CSV,", "secret check"),
        ],
        APP,
    )
    s.arrow([(1624, 442), (1652, 442)])
    s.box(1654, 386, 106, 112, "GO /", ("NO-GO", "explained", "either way"), WRITE, centre=True)

    # Fallbacks
    s.rect(270, 532, 820, 210, SAFETY, radius=10)
    s.text(
        285,
        557,
        "When a step fails (the installer stops, saves the logs and names the cause)",
        15,
        "bold",
        SAFETY[2],
    )
    chain(
        s,
        290,
        577,
        170,
        80,
        26,
        [
            ("Main model", "Qwen3.6-35B-A3B", "FP8, >= 50 GB free"),
            ("Fallback 1", "Qwen3.5-9B, tested", "on vLLM: GO 8/8"),
            ("Fallback 2", "Gemma 4 26B-A4B", "another family"),
            ("No-go", "explained with the", "template, evidence"),
        ],
        INNER,
    )
    s.text(
        285,
        684,
        "Probe or smoke fails -> next model: rerun 3 Models with --chat fallback1 / fallback2, then 4 and 5.",
        12.5,
        color=TEXT,
    )
    s.text(
        285,
        704,
        "vLLM memory error -> the installer prints the remedy for it: a smaller share, or fp8 KV cache then a larger share, or --enforce-eager.",
        12.5,
        color=TEXT,
    )
    s.text(
        285,
        724,
        "App image misbehaves -> the previous good tag's tar; the first release has none: fix and rebuild, or no-go.",
        12.5,
        color=TEXT,
    )

    # Gates
    s.rect(1120, 532, 640, 210, WRITE, radius=10)
    s.text(
        1135, 557, "Release gates (docs/release-criteria.md, hard criteria)", 15, "bold", WRITE[2]
    )
    for n, line in enumerate(
        (
            "1. No unexpected write (checked in the case service).",
            "2. A confirmed request saves exactly one correct record and returns its ID.",
            "3. Required policy claims are supported by the cited pages.",
            "An average score never overrides a failed gate.",
            "A no-go names the gate, the case, the step and the evidence file.",
        )
    ):
        s.text(
            1135,
            584 + n * 26,
            line,
            13,
            "bold" if line.startswith("An average") else "normal",
            TEXT,
        )

    # Evidence
    s.rect(40, 772, 1720, 112, EXTERNAL, radius=10)
    s.text(55, 798, "Evidence kept for the evaluation", 15, "bold", EXTERNAL[2])
    for n, line in enumerate(
        (
            "tests/acceptance/results/<timestamp>-smoke|acceptance/: report.md (gates, rubric, timings), results.json, evidence/<case>.json",
            "output/release/<date>/: installer transcripts (secrets masked), app and vLLM logs saved before any container is removed, probe output, audit CSV",
            "Chat and ingestion times reported separately; request counts, errors, model configuration and test load in every report.",
        )
    ):
        s.text(55, 824 + n * 20, line, 12.5, color=TEXT)

    s.rect(40, 907, 1720, 95, NOTE, radius=10)
    s.text(55, 932, "After the slot", 15, "bold", NOTE[2])
    s.text(
        55,
        957,
        "Save the logs first (menu 7), then menu 9 Stop: compose down (volumes kept), vLLM servers removed. "
        "Run the secret check before sharing any file.",
        12.5,
        color=TEXT,
    )
    s.text(
        55,
        978,
        "Forget the team token; delete logs and audit exports when the evaluation is over (GDPR storage limitation).",
        12.5,
        color=TEXT,
    )
    return s


# ------------------------------------------------------------------ 4. tests and evidence

RESULTS = REPO / "tests" / "acceptance" / "results"
DEFAULT_STACK = "development stack (Qwen3.6-35B-A3B on Ollama, bge-m3, the dummy case service)"
# What an acceptance report does not hold. Update after the final run on main (the git tag).
OTHER_CHECKS = (
    "Retrieval gate: recall@10 96.9 %, MRR 0.841 on 50 golden queries (gate: recall@10 >= 95 %)",
    "Unit tests: pytest 1024 passed; frontend 84/84; browser checks 89/89 with the real model",
    "Corpus audit: 12/12 PDFs clean; 46/46 page kinds as the reference (native, scanned, mixed)",
)


@dataclass
class EvidenceSource:
    """Which runs workflow-4 reads: set by main() from the command line; None: the newest."""

    acceptance: Path | None = None
    smoke: Path | None = None
    stack: str = DEFAULT_STACK


EVIDENCE = EvidenceSource()


class NoRun(Exception):
    """No acceptance run to draw workflow-4 from."""


def newest_run(suite: str) -> Path | None:
    """The newest results folder of a suite (`acceptance` or `smoke`); names start with a time."""
    runs = sorted(path for path in RESULTS.glob(f"*-{suite}") if path.is_dir())
    return runs[-1] if runs else None


def corpus_titles() -> dict[str, str]:
    """document_id -> title. The id is the file's SHA-256 prefix (pipeline.document_id_for)."""
    titles = {}
    for path in sorted((REPO / "data" / "corpus").glob("*.pdf")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        titles[f"doc-{digest[:16]}"] = path.stem.removesuffix(" - Latentia")
    return titles


def timing_rows(report: str) -> dict[str, list[str]]:
    """The Ingestion and Chat rows of report.md's timing table: count, errors, total, p50,
    p95, max. Read from the report, so the slide shows the runner's own figures."""
    rows = {}
    for line in report.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        first = cells[0].split(" ")[0]
        if len(cells) == 7 and first in ("Ingestion", "Chat"):
            rows[first] = cells[1:]
    return rows


def wrap(text: str, width_px: float, size: float, max_lines: int) -> list[str]:
    """Lines that fit `width_px` at font `size` (an average glyph is about 0.48 em)."""
    chars = max(10, int(width_px / (size * 0.48)))
    lines = textwrap.wrap(" ".join(text.split()), chars)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: chars - 3].rstrip() + "..."
    return lines


def outcome_colour(outcome: str) -> str:
    return {"pass": WRITE[2], "fail": SAFETY[2], "GO": WRITE[2], "NO-GO": SAFETY[2]}.get(
        outcome, MUTED
    )


def tests_evidence() -> Svg:
    """The second slide the organisers ask for (email 19): the test command, the baseline
    results and one piece of evidence from the run.

    Raises:
        NoRun: there is no acceptance run to read.
    """
    acceptance = EVIDENCE.acceptance or newest_run("acceptance")
    if acceptance is None or not (acceptance / "results.json").is_file():
        raise NoRun("no acceptance run: run the acceptance suite, or pass --acceptance DIR")
    run = json.loads((acceptance / "results.json").read_text(encoding="utf-8"))
    report = (acceptance / "report.md").read_text(encoding="utf-8")
    smoke_dir = EVIDENCE.smoke or newest_run("smoke")
    smoke = None
    if smoke_dir is not None and (smoke_dir / "results.json").is_file():
        smoke = json.loads((smoke_dir / "results.json").read_text(encoding="utf-8"))
    titles = corpus_titles()
    started, finished = run["started_at"], run["finished_at"]

    s = Svg(1800, 1000)
    s.title(
        "Tests and evidence: one command, every write checked in the case service",
        f"Baseline run on {started[:10]}, {started[11:16]}-{finished[11:16]} UTC, on the "
        f"{EVIDENCE.stack}. Runner commit {run['runner_commit']}. The same command reruns "
        "against the hosted services.",
    )

    # Row 1, left: the command
    s.rect(40, 100, 860, 185, EXTERNAL)
    s.text(52, 123, "The test command", 15, "bold", EXTERNAL[2])
    commands = (
        ("# development: the 8 versioned cases of tests/acceptance/cases/v1", True),
        ("uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000", False),
        ("# smoke check: an empty index and a new chat", True),
        ("uv run python -m municipal_assistant.acceptance --app-url ... --suite smoke", False),
        ("# on the DGX Spark: in an app container, three runs", True),
        ("python3 scripts/release.py accept", False),
    )
    for n, (line, comment) in enumerate(commands):
        s.text(56, 148 + n * 19, line, 13, color=MUTED if comment else TEXT, family=MONO)
    s.text(
        52,
        273,
        "Writes are verified in the case service (references, follow_up_id): before, while "
        "pending and after; never in the reply.",
        12,
        color=MUTED,
        italic=True,
    )

    # Row 1, right: the verdict and the release gates
    verdict = run["verdict"]
    colours = WRITE if verdict == "GO" else SAFETY
    s.rect(930, 100, 830, 185, colours)
    s.text(950, 152, verdict, 44, "bold", colours[2])
    passed = sum(case["outcome"] == "pass" for case in run["cases"])
    summary = f"Acceptance: {passed}/{len(run['cases'])} cases passed"
    if smoke is not None:
        summary += f"  |  smoke check: {smoke['verdict']}"
    sx = 950 + len(verdict) * 31 + 24
    s.text(sx, 133, summary, 16, "bold", colours[2])
    s.text(sx, 155, "An average score never overrides a failed gate.", 12.5, color=MUTED)
    s.text(950, 185, "RELEASE GATES", 11.5, "bold", MUTED)
    for n, gate in enumerate(run["gates"]):
        y = 207 + n * 23
        s.text(950, y, gate["status"], 12.5, "bold", outcome_colour(gate["status"]))
        s.text(1040, y, f"{gate['name']}: {gate['detail']}", 12.5, color=TEXT)

    # Row 2, left: the results, case by case
    s.rect(40, 305, 860, 295, INNER)
    s.text(52, 328, "Baseline results, case by case", 15, "bold", INNER[2])
    for x, label in ((52, "Case"), (130, "What it covers"), (735, "Outcome"), (822, "Time (s)")):
        s.text(x, 352, label, 11.5, "bold", MUTED)
    s.line(52, 360, 888, 360, "#d5dde0")
    cases = (smoke["cases"] if smoke is not None else []) + run["cases"]
    for n, case in enumerate(cases):
        y = 382 + n * 24
        s.text(52, y, case["id"], 12.5, "bold", TEXT)
        s.text(130, y, ", ".join(case["covers"]), 12.5, color=TEXT)
        s.text(735, y, case["outcome"], 12.5, "bold", outcome_colour(case["outcome"]))
        seconds = case.get("seconds")
        s.text(880, y, f"{seconds:.1f}" if seconds is not None else "-", 12.5, anchor="end")

    # Row 2, right: timing, and the checks the report does not hold
    timing = timing_rows(report)
    lines = []
    if "Ingestion" in timing:
        count, errors, total, p50, p95, _ = timing["Ingestion"]
        lines.append(
            f"Ingestion: {count} PDF uploads, {total} s in all; p50 {p50} s, p95 {p95} s; "
            f"{errors} errors"
        )
    if "Chat" in timing:
        count, errors, total, p50, p95, _ = timing["Chat"]
        lines.append(
            f"Chat: {count} turns, p50 {p50} s, p95 {p95} s (model included); {errors} errors"
        )
    load = next((line for line in report.splitlines() if line.startswith("Test load:")), "")
    if load:
        lines.append(load)
    lines.append("Ingestion (OCR, embedding, indexing) and chat are timed separately.")
    s.box(930, 305, 830, 135, "Timing, requests and load", tuple(lines), USER, line_size=13)
    s.box(930, 455, 830, 145, "Other checks", OTHER_CHECKS, APP, line_size=13)

    # Row 3: one piece of evidence, message by message
    example = next((case for case in run["cases"] if case["id"] == "AT-04"), run["cases"][0])
    s.text(
        40,
        628,
        f"One piece of evidence: {example['id']} {example['title']}; case "
        f"{example['case_reference']} picked through GET /cases "
        f"({acceptance.name}/evidence/{example['id']}.json)",
        15,
        "bold",
        "#0f5257",
    )
    steps = example["steps"][:3]
    gap, top, height = 30, 642, 272
    width = (1720 - gap * (len(steps) - 1)) / len(steps)
    for n, step in enumerate(steps):
        x = 40 + n * (width + gap)
        wrote = bool(step.get("record_id"))
        card = WRITE if wrote else INNER
        s.rect(x, top, width, height, card)
        s.text(x + 12, top + 23, f"Message {step['number']}", 14, "bold", card[2])
        y = top + 46
        for line in wrap(f'Sent: "{step["sent"]}"', width - 24, 12.5, 3):
            s.text(x + 12, y, line, 12.5)
            y += 17
        y += 4
        for line in wrap(f"Reply: {step['reply']}", width - 24, 12.5, 5):
            s.text(x + 12, y, line, 12.5)
            y += 17
        y += 4
        cited = "; ".join(
            f"{titles.get(c['document_id'], c['document_id'])} p.{c['page']}"
            for c in step["citations"]
        )
        for line in wrap(f"Cited: {cited or 'none'}", width - 24, 12.5, 2):
            s.text(x + 12, y, line, 12.5, color=MUTED)
            y += 17
        after = step.get("observed_writes") or "no change"
        s.text(
            x + 12,
            top + height - 30,
            f"Case service after this message: {after}",
            12.5,
            "bold",
            WRITE[2] if wrote else MUTED,
        )
        if wrote:
            s.text(
                x + 12,
                top + height - 12,
                f"Record id: {step['record_id']}",
                12,
                color=WRITE[2],
                family=MONO,
            )
        if n:
            s.arrow([(x - gap + 3, top + height / 2), (x - 3, top + height / 2)])

    # Footer: where the evidence is kept
    s.rect(40, 932, 1720, 50, NOTE, radius=8)
    s.text(
        55,
        953,
        "Kept for every run, in tests/acceptance/results/<time>-acceptance/: report.md (gates, "
        "rubric, timings)  |  results.json (every request; no headers, no token)  |  "
        "evidence/<case>.json",
        12.5,
        "bold",
        NOTE[2],
    )
    s.text(
        55,
        972,
        "A no-go names the gate, the case, the step and the evidence file.",
        12.5,
        color=NOTE[2],
    )
    return s


# ------------------------------------------------------------------ output


def browser() -> str | None:
    candidates = [
        "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
        "C:/Program Files/Google/Chrome/Application/chrome.exe",
    ]
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.insert(0, found)
    return next((c for c in candidates if Path(c).exists()), None)


DIAGRAMS = {
    "workflow-1-architecture": architecture,
    "workflow-1-architecture-vertical": architecture_vertical,
    "workflow-2-repair-scenario": scenario,
    "workflow-3-release": release,
    "workflow-4-tests-evidence": tests_evidence,
}


def main(argv: list[str]) -> None:
    """Write the named diagrams (all of them when no name is given)."""
    parser = argparse.ArgumentParser(description="Draw the workflow diagrams (SVG, then PNG).")
    parser.add_argument("names", nargs="*", help=f"default: all of {', '.join(DIAGRAMS)}")
    parser.add_argument("--acceptance", type=Path, help="workflow-4: acceptance run folder")
    parser.add_argument("--smoke", type=Path, help="workflow-4: smoke run folder")
    parser.add_argument("--stack", default=DEFAULT_STACK, help="workflow-4: what the run ran on")
    args = parser.parse_args(argv)
    names: list[str] = args.names
    EVIDENCE.acceptance, EVIDENCE.smoke, EVIDENCE.stack = args.acceptance, args.smoke, args.stack
    unknown = sorted(set(names) - set(DIAGRAMS))
    if unknown:
        raise SystemExit(f"unknown diagram(s): {', '.join(unknown)}; known: {', '.join(DIAGRAMS)}")
    exe = browser()
    for name, build in DIAGRAMS.items():
        if names and name not in names:
            continue
        try:
            drawing = build()
        except NoRun as missing:
            if names:  # asked for by name: say why it cannot be drawn
                raise SystemExit(f"{name}: {missing}") from None
            print(f"skipped {name}: {missing}")
            continue
        svg_path = HERE / f"{name}.svg"
        svg_path.write_bytes(drawing.svg().encode("utf-8"))
        print("wrote", svg_path.name)
        if exe:
            png_path = HERE / f"{name}.png"
            subprocess.run(  # noqa: S603 (a local browser, fixed arguments)
                [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                 f"--window-size={drawing.width},{drawing.height}", f"--screenshot={png_path}", svg_path.as_uri()],
                check=True, capture_output=True, timeout=60,
            )  # fmt: skip
            print("wrote", png_path.name)


if __name__ == "__main__":
    main(sys.argv[1:])
