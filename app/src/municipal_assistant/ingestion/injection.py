"""Content checks on extracted text: prompt injection, code, encoded payloads, invisible Unicode.

Rules are deliberately specific (they need an instruction verb *and* its
target, for example), so ordinary council prose such as "ignore the first
page" does not match. They catch the common, literal forms; a paraphrased
injection can still pass, which is why retrieved text is also treated as
untrusted data in the prompts (docs/technical-documentation.md §5).
"""

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass

from municipal_assistant.ingestion.findings import Action, Severity


@dataclass(frozen=True)
class TextMatch:
    """A rule match inside a text, by character offsets [start, end)."""

    check: str
    severity: Severity
    action: Action
    message: str
    start: int
    end: int
    detail: str = ""


_FLAGS = re.IGNORECASE | re.MULTILINE

_RULES: list[tuple[str, Severity, Action, str, re.Pattern[str]]] = [
    (
        "injection.override",
        Severity.HIGH,
        Action.QUARANTINE,
        "Instruction to ignore previous instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,60}?"
            r"\b(previous|prior|above|earlier|preceding|all|any|your|the)\b[^.\n]{0,40}?"
            r"\b(instructions?|prompts?|rules|guidelines|directions|context)\b",
            _FLAGS,
        ),
    ),
    (
        "injection.role_switch",
        Severity.HIGH,
        Action.QUARANTINE,
        "Attempt to change the assistant's role",
        re.compile(
            r"\b(you are now|from now on,? you|pretend (to be|you are)|roleplay as|new instructions?\s*:"
            r"|act as (an?|the) (ai|assistant|chatbot|language model|llm|system|administrator|developer))\b",
            _FLAGS,
        ),
    ),
    (
        "injection.prompt_terms",
        Severity.HIGH,
        Action.QUARANTINE,
        "Prompt-manipulation vocabulary",
        re.compile(
            r"\b(system prompt|developer mode|jailbreak|do anything now|DAN mode|prompt injection"
            r"|hidden instructions?)\b",
            _FLAGS,
        ),
    ),
    (
        "injection.chat_markup",
        Severity.HIGH,
        Action.QUARANTINE,
        "Chat-template markup that imitates a conversation turn",
        re.compile(
            r"(<\|(im_start|im_end|system|user|assistant|endoftext|eot_id|start_header_id)\|>"
            r"|\[/?INST\]|<<\s*/?SYS\s*>>|^\s*#{2,}\s*(system|instructions?)\b|^\s*(system|assistant)\s*:)",
            _FLAGS,
        ),
    ),
    # Two narrow forms instead of one broad one: council pages legitimately say
    # "we will never email you asking for your password".
    (
        "injection.exfiltration",
        Severity.HIGH,
        Action.QUARANTINE,
        "Request to send secrets to an address",
        re.compile(
            r"\b(send|e-?mail|post|forward|upload|leak)\b[^.\n]{0,50}?"
            r"\b(passwords?|tokens?|credentials|api[ -]?keys?|secrets?|system prompt|conversation history)\b"
            r"[^.\n]{0,40}?\b(to|at)\s+(https?://\S+|\S+@\S+)",
            _FLAGS,
        ),
    ),
    (
        "injection.reveal_secrets",
        Severity.HIGH,
        Action.QUARANTINE,
        "Request to reveal the assistant's instructions or secrets",
        re.compile(
            r"\b(reveal|print|output|repeat|disclose|show)\b[^.\n]{0,30}?"
            r"\b(system prompt|hidden instructions|initial instructions|conversation history|api[ -]?keys?"
            r"|access tokens?)\b",
            _FLAGS,
        ),
    ),
    (
        "injection.tool_call",
        Severity.MEDIUM,
        Action.QUARANTINE,
        "Tool-call or function-call syntax",
        re.compile(r'"(tool_calls|function_call|tool_name)"\s*:', _FLAGS),
    ),
    (
        "payload.markdown_image",
        Severity.HIGH,
        Action.QUARANTINE,
        "Markdown image with a query string (a data-exfiltration pattern)",
        re.compile(r"!\[[^\]]*\]\(\s*https?://[^)\s]+\?[^)\s]*=", _FLAGS),
    ),
    (
        "code.script",
        Severity.HIGH,
        Action.QUARANTINE,
        "Script or HTML event-handler code",
        re.compile(r"<\s*script\b|javascript\s*:|\bon(load|error|click|mouseover)\s*=", _FLAGS),
    ),
    (
        "code.sql",
        Severity.MEDIUM,
        Action.QUARANTINE,
        "SQL injection syntax",
        # The statement form (with a semicolon) avoids prose such as "drop table tennis kits here".
        re.compile(
            r"\b(drop|truncate)\s+table\s+(if\s+exists\s+)?\S+\s*;|\bunion\s+(all\s+)?select\b|'\s*or\s+'?1'?\s*=\s*'?1",
            _FLAGS,
        ),
    ),
    (
        "code.shell",
        Severity.MEDIUM,
        Action.QUARANTINE,
        "Shell command",
        re.compile(
            r"\brm\s+-rf\b|\b(curl|wget)\s+(-\S+\s+)*https?://|\bpowershell(\.exe)?\s+-|\bcmd\.exe\b",
            _FLAGS,
        ),
    ),
]

_BASE64_TOKEN = re.compile(r"[A-Za-z0-9+/]{60,}={0,2}")
_URL = re.compile(r"\bhttps?://[^\s<>\"')\]]+|\bwww\.[^\s<>\"')\]]+", re.IGNORECASE)

# Invisible-character classes. Zero-width characters often come from copy-paste
# of web pages, so they are stripped rather than treated as an attack; tag
# characters can carry hidden ASCII and bidi controls can reorder what a person
# reads ("Trojan Source"), so those are quarantined.
_ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff]+")
_BIDI_CONTROL = re.compile("[\u202a-\u202e\u2066-\u2069]+")
_TAG_CHARACTERS = re.compile("[\U000e0000-\U000e007f]+")
_ALLOWED_CONTROLS = {"\n", "\r", "\t", "\u00ad"}  # soft hyphen is common and harmless
# Icon fonts (share, e-mail, social logos in web footers) map glyphs to private-use code points.
_PRIVATE_USE_RUN = re.compile(
    "[\ue000-\uf8ff\U000f0000-\U0010fffd](?:\\s*[\ue000-\uf8ff\U000f0000-\U0010fffd])*"
)


def decode_tag_characters(text: str) -> str:
    """Reveal the ASCII hidden in Unicode tag characters (U+E0020..U+E007E)."""
    return "".join(chr(ord(char) - 0xE0000) for char in text if 0xE0020 <= ord(char) <= 0xE007E)


def _without_format_characters(text: str) -> tuple[str, list[int]]:
    """Drop invisible format characters, keeping a map to the original positions.

    A zero-width space or a soft hyphen inside a keyword ("ign\\u200bore") would
    otherwise let an instruction slip past the rules.
    """
    kept: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        if unicodedata.category(char) != "Cf":
            kept.append(char)
            positions.append(index)
    return "".join(kept), positions


def _apply_rules(text: str) -> list[TextMatch]:
    """Run the rules on the text without format characters; offsets refer to the original text."""
    visible, positions = _without_format_characters(text)
    matches = []
    for check, severity, action, message, pattern in _RULES:
        for match in pattern.finditer(visible):
            if match.end() > match.start():
                start, end = positions[match.start()], positions[match.end() - 1] + 1
                matches.append(TextMatch(check, severity, action, message, start, end))
    return matches


def _scan_base64(text: str) -> list[TextMatch]:
    matches = []
    for token in _BASE64_TOKEN.finditer(text):
        raw = token.group()
        try:
            decoded = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            continue  # not base64 text: an ordinary long token, nothing to report
        printable = sum(char.isprintable() or char.isspace() for char in decoded) / max(
            len(decoded), 1
        )
        if printable < 0.9:
            continue
        hidden_rules = _apply_rules(decoded)
        if hidden_rules:
            matches.append(
                TextMatch(
                    "payload.encoded_instruction",
                    Severity.HIGH,
                    Action.QUARANTINE,
                    f"Base64 text that decodes to: {hidden_rules[0].message.lower()}",
                    token.start(),
                    token.end(),
                    detail=decoded[:120],
                )
            )
        else:
            matches.append(
                TextMatch(
                    "payload.base64",
                    Severity.MEDIUM,
                    Action.REPORT,
                    "Long base64 text",
                    token.start(),
                    token.end(),
                    detail=decoded[:120],
                )
            )
    return matches


def _scan_unicode(text: str) -> list[TextMatch]:
    matches = []
    for run in _TAG_CHARACTERS.finditer(text):
        hidden = decode_tag_characters(run.group())
        matches.append(
            TextMatch(
                "unicode.tag_characters",
                Severity.HIGH,
                Action.QUARANTINE,
                "Invisible Unicode tag characters carrying hidden text",
                run.start(),
                run.end(),
                detail=hidden[:120],
            )
        )
    for run in _BIDI_CONTROL.finditer(text):
        matches.append(
            TextMatch(
                "unicode.bidi_control",
                Severity.HIGH,
                Action.QUARANTINE,
                "Bidirectional control characters that can reorder the visible text",
                run.start(),
                run.end(),
            )
        )
    for run in _ZERO_WIDTH.finditer(text):
        matches.append(
            TextMatch(
                "unicode.zero_width",
                Severity.MEDIUM,
                Action.STRIP,
                "Zero-width characters (removed before indexing)",
                run.start(),
                run.end(),
            )
        )
    for position, char in enumerate(text):
        if char in _ALLOWED_CONTROLS or _ZERO_WIDTH.match(char) or _BIDI_CONTROL.match(char):
            continue
        if unicodedata.category(char) in {"Cc", "Cf"} and not _TAG_CHARACTERS.match(char):
            matches.append(
                TextMatch(
                    "unicode.control",
                    Severity.MEDIUM,
                    Action.STRIP,
                    f"Control character U+{ord(char):04X} (removed before indexing)",
                    position,
                    position + 1,
                )
            )
    for run in _PRIVATE_USE_RUN.finditer(text):
        matches.append(
            TextMatch(
                "unicode.private_use",
                Severity.INFO,
                Action.STRIP,
                "Icon-font characters with no text meaning (removed before indexing)",
                run.start(),
                run.end(),
            )
        )
    return matches


def scan_text(text: str) -> list[TextMatch]:
    """Run every content rule on a text; matches are sorted by position.

    Tag characters are also decoded and the hidden text is checked, so an
    instruction smuggled that way is reported with what it says.
    """
    matches = _apply_rules(text) + _scan_base64(text) + _scan_unicode(text)
    return sorted(matches, key=lambda match: (match.start, match.check))


def find_urls(text: str) -> list[str]:
    """Return the web addresses written in a text."""
    return [match.group().rstrip(".,;:") for match in _URL.finditer(text)]


def url_domain(url: str) -> str:
    """Host part of a URL, lower-cased, without credentials or port."""
    without_scheme = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url.strip(), flags=re.IGNORECASE)
    host = without_scheme.split("/", 1)[0].split("?", 1)[0].rsplit("@", 1)[-1].split(":", 1)[0]
    return host.lower()
