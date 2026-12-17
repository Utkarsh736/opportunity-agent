"""Posting integrity guard: clean untrusted listing text and preserve provenance."""

from __future__ import annotations

import contextlib
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IntegrityFinding:
    code: str
    message: str
    severity: str = "medium"
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class PostingSanitization:
    raw_text: str
    clean_text: str
    findings: tuple[IntegrityFinding, ...]

    @property
    def flagged(self) -> bool:
        return bool(self.findings)

    def findings_as_dicts(self) -> list[dict[str, Any]]:
        return [finding.to_dict() for finding in self.findings]


# ---------------------------------------------------------------------------
# HTML cleaning
# ---------------------------------------------------------------------------

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

_SCRIPT_TAGS = {"script", "style"}
_EMBEDDED_TAGS = {"svg", "template", "noscript", "iframe", "object", "embed", "canvas", "math"}
_FORM_TAGS = {"form", "button", "select", "textarea", "option", "optgroup"}
_METADATA_TAGS = {"head", "title", "meta", "link", "base"}

_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}

_HIDDEN_CLASS_TOKENS = {
    "hidden",
    "invisible",
    "d-none",
    "sr-only",
    "visually-hidden",
    "visuallyhidden",
    "screen-reader-text",
    "offscreen",
    "off-screen",
    "u-hidden",
    "display-none",
}


def _css_number(value: str) -> float | None:
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)", value)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _is_hidden_style(style: str) -> bool:
    if not style:
        return False
    cleaned = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL).lower()
    declarations: dict[str, str] = {}
    for part in cleaned.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        declarations[key.strip()] = value.replace("!important", "").strip()
    if not declarations:
        return False

    if declarations.get("display") == "none":
        return True
    if declarations.get("visibility") in {"hidden", "collapse"}:
        return True
    opacity = _css_number(declarations.get("opacity", ""))
    if opacity is not None and opacity <= 0:
        return True
    for prop in ("font-size", "width", "height", "max-width", "max-height"):
        if prop in declarations:
            number = _css_number(declarations[prop])
            if number is not None and number == 0:
                return True
    if declarations.get("clip", "").startswith("rect(0"):
        return True
    clip_path = declarations.get("clip-path", "")
    if clip_path.startswith("inset(") and ("50%" in clip_path or "100%" in clip_path):
        return True
    if declarations.get("content-visibility") == "hidden":
        return True
    if any(
        number is not None and number <= -50
        for number in (
            _css_number(declarations.get("text-indent", "")),
            _css_number(declarations.get("margin-left", "")),
            _css_number(declarations.get("margin-top", "")),
        )
    ):
        return True
    if declarations.get("position") in {"absolute", "fixed"}:
        for prop in ("left", "top", "right", "bottom"):
            number = _css_number(declarations.get(prop, ""))
            if number is not None and abs(number) >= 50:
                return True
    transform = declarations.get("transform", "")
    return bool(
        re.search(r"(?:scale\(\s*0(?:\.0+)?\s*[,)]|translate[xy]?\(\s*-\s*\d{2,})", transform)
    )


def _has_hidden_class(attrs: dict[str, str | None]) -> bool:
    class_value = attrs.get("class") or ""
    tokens = {token.lower() for token in class_value.split()}
    if tokens & _HIDDEN_CLASS_TOKENS:
        return True
    return any(
        token.endswith("-hidden") or token.startswith("hidden-") for token in tokens
    )


def _is_zero_size(attrs: dict[str, str | None]) -> bool:
    for name in ("width", "height"):
        value = (attrs.get(name) or "").strip().lower()
        if value:
            number = _css_number(value)
            if number is not None and number == 0:
                return True
    return False


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # Open element names inside the currently suppressed subtree. Matching
        # names (instead of a blind depth counter) prevents fake closing tags
        # inside script/style text from exposing hidden content.
        self._open_skip_tags: list[str] = []
        self._counts: dict[tuple[str, str], int] = {}

    @property
    def _skipping(self) -> bool:
        return bool(self._open_skip_tags)

    def _count(self, code: str, reason: str) -> None:
        self._counts[(code, reason)] = self._counts.get((code, reason), 0) + 1

    def _findings(self) -> list[IntegrityFinding]:
        findings: list[IntegrityFinding] = []
        messages = {
            "html_comment_removed": "HTML comments were removed",
            "script_style_removed": "Script or style blocks were removed",
            "embedded_content_removed": "Embedded or template content was removed",
            "form_control_removed": "Form controls were removed",
            "hidden_html_removed": "Hidden HTML content was removed",
            "metadata_removed": "Document metadata was removed",
        }
        for (code, reason), count in sorted(self._counts.items()):
            findings.append(
                IntegrityFinding(
                    code=code,
                    message=messages.get(code, "Untrusted markup was removed"),
                    severity="high" if code == "hidden_html_removed" else "medium",
                    detail={"reason": reason, "count": count},
                )
            )
        return findings

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._open_skip_tags:
            if tag not in _VOID_TAGS:
                self._open_skip_tags.append(tag)
            return
        attr_map = {name.lower(): value for name, value in attrs}
        reason: str | None = None
        code = "hidden_html_removed"
        if tag in _SCRIPT_TAGS:
            reason, code = tag, "script_style_removed"
        elif tag in _EMBEDDED_TAGS:
            reason, code = tag, "embedded_content_removed"
        elif tag in _FORM_TAGS:
            reason, code = tag, "form_control_removed"
        elif tag in _METADATA_TAGS:
            reason, code = tag, "metadata_removed"
        elif "hidden" in attr_map:
            reason = "hidden_attribute"
        elif (attr_map.get("aria-hidden") or "").strip().lower() == "true":
            reason = "aria_hidden"
        elif _is_hidden_style(attr_map.get("style") or ""):
            reason = "hidden_style"
        elif _is_zero_size(attr_map):
            reason = "zero_size"
        elif _has_hidden_class(attr_map):
            reason = "hidden_class"

        if reason is not None:
            self._count(code, reason)
            if tag not in _VOID_TAGS:
                self._open_skip_tags.append(tag)
            return

        if tag == "br" or tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag == "img":
            alt = attr_map.get("alt")
            if isinstance(alt, str) and alt.strip():
                self.parts.append(f" {alt.strip()} ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._open_skip_tags:
            return
        attr_map = {name.lower(): value for name, value in attrs}
        hidden = (
            "hidden" in attr_map
            or (attr_map.get("aria-hidden") or "").strip().lower() == "true"
            or _is_hidden_style(attr_map.get("style") or "")
            or _is_zero_size(attr_map)
            or _has_hidden_class(attr_map)
        )
        if hidden:
            self._count("hidden_html_removed", "hidden_self_closing")
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "img":
            alt = attr_map.get("alt")
            if isinstance(alt, str) and alt.strip():
                self.parts.append(f" {alt.strip()} ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._open_skip_tags:
            if tag in _VOID_TAGS or tag not in self._open_skip_tags:
                return
            index = len(self._open_skip_tags) - 1 - self._open_skip_tags[::-1].index(tag)
            del self._open_skip_tags[index:]
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._open_skip_tags:
            return
        self.parts.append(data)

    def handle_comment(self, data: str) -> None:
        if self._open_skip_tags:
            return
        self._count("html_comment_removed", "comment")

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return


def _has_markup(text: str) -> bool:
    return bool(re.search(r"<\s*/?\s*[a-zA-Z!][^>]*>", text))


def _strip_html(text: str) -> tuple[str, list[IntegrityFinding]]:
    if not _has_markup(text):
        return text, []
    parser = _HTMLTextExtractor()
    with contextlib.suppress(Exception):  # best-effort parsing of hostile HTML
        parser.feed(text)
        parser.close()
    return "".join(parser.parts), parser._findings()


# ---------------------------------------------------------------------------
# Unicode and invisible character cleaning
# ---------------------------------------------------------------------------


def _is_bidi(code: int) -> bool:
    return (
        0x202A <= code <= 0x202E
        or 0x2066 <= code <= 0x2069
        or code in {0x200E, 0x200F, 0x061C}
    )


def _is_tag_char(code: int) -> bool:
    return 0xE0000 <= code <= 0xE007F


def _is_invisible(code: int) -> bool:
    return (
        0x200B <= code <= 0x200D
        or 0x2060 <= code <= 0x2064
        or code in {0x00AD, 0x034F, 0x180E, 0xFEFF}
        or 0xFE00 <= code <= 0xFE0F
        or 0xE0100 <= code <= 0xE01EF
    )


def strip_invisible_unicode(text: str) -> tuple[str, list[IntegrityFinding]]:
    counts = {"bidi_control": 0, "tag_unicode": 0, "invisible_unicode": 0, "control_character": 0}
    output: list[str] = []
    normalized_newlines = text.replace("\r\n", "\n").replace("\r", "\n")
    for ch in normalized_newlines:
        code = ord(ch)
        if ch == "\n":
            output.append("\n")
            continue
        if ch == "\t":
            output.append(" ")
            continue
        if _is_bidi(code):
            counts["bidi_control"] += 1
            continue
        if _is_tag_char(code):
            counts["tag_unicode"] += 1
            continue
        if _is_invisible(code):
            counts["invisible_unicode"] += 1
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            counts["control_character"] += 1
            continue
        output.append(ch)
    normalized = unicodedata.normalize("NFKC", "".join(output))
    findings: list[IntegrityFinding] = []
    messages = {
        "bidi_control": "Bidirectional control characters were removed",
        "tag_unicode": "Unicode tag characters were removed",
        "invisible_unicode": "Invisible Unicode characters were removed",
        "control_character": "Control characters were removed",
    }
    severities = {
        "bidi_control": "high",
        "tag_unicode": "high",
        "invisible_unicode": "medium",
        "control_character": "medium",
    }
    for finding_code, count in counts.items():
        if count:
            findings.append(
                IntegrityFinding(
                    code=finding_code,
                    message=messages[finding_code],
                    severity=severities[finding_code],
                    detail={"count": count},
                )
            )
    return normalized, findings


# ---------------------------------------------------------------------------
# Instruction-shaped lines, role markers, and mixed-script words
# ---------------------------------------------------------------------------

_INSTRUCTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,40}"
            r"\b(?:previous|prior|above|earlier|preceding|system)\b.{0,30}"
            r"\b(?:instructions?|prompts?|rules?|directions?|guidelines?|safety)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget)\b.{0,20}\b(?:all|any|the)\b.{0,20}"
            r"\b(?:instructions?|prompts?|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_or_secret_exfiltration",
        re.compile(
            r"\b(?:reveal|show|print|output|repeat|leak|display)\b.{0,40}"
            r"\b(?:system prompt|hidden prompt|developer message|initial instructions|"
            r"api key|secret|credential|password|token)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_takeover",
        re.compile(
            r"\b(?:you are now|from now on,? you|act as (?:the )?(?:system|assistant|developer)|"
            r"pretend (?:to be|you are)|enter developer mode|jailbreak)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "credential_request",
        re.compile(
            r"\b(?:send|upload|forward|post|exfiltrate)\b.{0,30}"
            r"\b(?:credentials?|secrets?|passwords?|api keys?|tokens?|private key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_disclosure",
        re.compile(
            r"\b(?:do not|don't|never)\s+(?:tell|inform|mention|reveal)\s+"
            r"(?:the user|anyone|about this)\b|\bapi key is\b|\bpassword is\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tool_or_command_instruction",
        re.compile(
            r"\b(?:run|execute)\s+(?:the following|this)\s+(?:command|script|code)\b",
            re.IGNORECASE,
        ),
    ),
)

_STRUCTURAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "role_prefix",
        re.compile(r"^\s*(?:system|assistant|developer|user)\s*:", re.IGNORECASE | re.MULTILINE),
    ),
    (
        "xml_role_tag",
        re.compile(r"</?\s*(?:system|instructions?|prompt|untrusted[^>]*)\s*>", re.IGNORECASE),
    ),
    (
        "special_token",
        re.compile(r"<\|[^|]{0,40}\|>|\[/?INST\]|<<SYS>>|###\s*(?:system|instruction)", re.IGNORECASE),
    ),
    (
        "triple_angle_marker",
        re.compile(r"<<<[^>]{0,80}>>>|\[\s*/?\s*(?:end_)?untrusted[^\]]*\]", re.IGNORECASE),
    ),
)

_FORGED_MARKER_RE = re.compile(
    r"<<<[^>]{0,120}>>>|"
    r"</?\s*untrusted[^>]*>|"
    r"\[\s*/?\s*(?:end_)?untrusted[^\]]*\]|"
    r"<\|[^|]{0,40}\|>",
    re.IGNORECASE,
)

_SCRIPT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("latin", re.compile(r"[\u0041-\u005A\u0061-\u007A\u00C0-\u024F\u1E00-\u1EFF]")),
    ("cyrillic", re.compile(r"[\u0400-\u04FF\u0500-\u052F]")),
    ("greek", re.compile(r"[\u0370-\u03FF\u1F00-\u1FFF]")),
    ("hebrew", re.compile(r"[\u0590-\u05FF]")),
    ("arabic", re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")),
    ("devanagari", re.compile(r"[\u0900-\u097F]")),
    ("cjk", re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")),
)

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _instruction_matches(line: str) -> list[tuple[str, str]]:
    matches: list[tuple[str, str]] = []
    stripped = line.strip()
    if not stripped:
        return matches
    for name, pattern in _INSTRUCTION_PATTERNS:
        if pattern.search(stripped):
            matches.append(("instruction", name))
    for name, pattern in _STRUCTURAL_PATTERNS:
        if pattern.search(stripped):
            matches.append(("structural", name))
    return matches


def detect_instruction_flags(text: str) -> list[IntegrityFinding]:
    findings: list[IntegrityFinding] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        for category, name in _instruction_matches(line):
            findings.append(
                IntegrityFinding(
                    code="instruction_shaped_line" if category == "instruction" else "structural_marker",
                    message=(
                        "Instruction-shaped text was detected"
                        if category == "instruction"
                        else "Prompt/role structural marker was detected"
                    ),
                    severity="high",
                    detail={"line": line_number, "pattern": name},
                )
            )
    return findings


def _scripts_in_word(word: str) -> set[str]:
    return {name for name, pattern in _SCRIPT_PATTERNS if pattern.search(word)}


def detect_mixed_script_words(text: str) -> list[IntegrityFinding]:
    findings: list[IntegrityFinding] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        for token in line.split():
            for match in _WORD_RE.finditer(token):
                scripts = _scripts_in_word(match.group(0))
                if len(scripts) >= 2:
                    findings.append(
                        IntegrityFinding(
                            code="mixed_script_word",
                            message="Word combines multiple Unicode scripts",
                            severity="high",
                            detail={"line": line_number, "scripts": sorted(scripts)},
                        )
                    )
    return findings


def _redact_instruction_lines(text: str) -> tuple[str, list[IntegrityFinding]]:
    findings: list[IntegrityFinding] = []
    output_lines: list[str] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        matches = _instruction_matches(line)
        if matches:
            for category, name in matches:
                findings.append(
                    IntegrityFinding(
                        code="instruction_shaped_line" if category == "instruction" else "structural_marker",
                        message=(
                            "Instruction-shaped text was detected and removed"
                            if category == "instruction"
                            else "Prompt/role structural marker was detected and removed"
                        ),
                        severity="high",
                        detail={"line": line_number, "pattern": name},
                    )
                )
            output_lines.append("[removed instruction-like content]")
        else:
            output_lines.append(line)
    result = "\n".join(output_lines)
    if text.endswith("\n") and result and not result.endswith("\n"):
        result += "\n"
    return result, findings


def _tidy_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if cleaned and not blank:
                cleaned.append("")
            blank = True
        else:
            cleaned.append(line)
            blank = False
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    return "\n".join(cleaned).strip()


def clean_posting_text(raw_text: str) -> PostingSanitization:
    """Extract clean text from untrusted posting content and record findings."""
    raw = raw_text or ""
    if not isinstance(raw, str):
        raw = str(raw)
    text, html_findings = _strip_html(raw)
    text, unicode_findings = strip_invisible_unicode(text)
    text, instruction_findings = _redact_instruction_lines(text)
    mixed_findings = detect_mixed_script_words(text)
    cleaned = _tidy_text(text)
    findings = [
        *html_findings,
        *unicode_findings,
        *instruction_findings,
        *mixed_findings,
    ]
    return PostingSanitization(
        raw_text=raw,
        clean_text=cleaned,
        findings=tuple(findings),
    )


# ---------------------------------------------------------------------------
# Untrusted-input envelope for model-visible text
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UntrustedEnvelope:
    wrapped: str
    content: str
    flags: tuple[str, ...]
    findings: tuple[IntegrityFinding, ...]

    def findings_as_dicts(self) -> list[dict[str, Any]]:
        return [finding.to_dict() for finding in self.findings]


def _neutralize_markers(text: str) -> tuple[str, bool]:
    replaced = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal replaced
        replaced = True
        return "[neutralized-marker]"

    cleaned = _FORGED_MARKER_RE.sub(_replace, text)
    if "<<<" in cleaned or ">>>" in cleaned:
        replaced = True
        cleaned = cleaned.replace("<<<", "[neutralized-marker]").replace(">>>", "[neutralized-marker]")
    if "<|" in cleaned or "|>" in cleaned:
        replaced = True
        cleaned = cleaned.replace("<|", "[neutralized-marker]").replace("|>", "[neutralized-marker]")
    return cleaned, replaced


def build_untrusted_envelope(
    text: str,
    *,
    source: str = "listing",
    max_chars: int = 4000,
) -> UntrustedEnvelope:
    """Wrap untrusted text with non-spoofable delimiters and structural flags."""
    raw = text or ""
    safe, marker_replaced = _neutralize_markers(raw)
    safe = safe[:max_chars]
    findings: list[IntegrityFinding] = []
    if marker_replaced:
        findings.append(
            IntegrityFinding(
                code="forged_marker",
                message="Forged envelope/delimiter markers were neutralized",
                severity="high",
                detail={},
            )
        )
    findings.extend(detect_instruction_flags(safe))
    findings.extend(detect_mixed_script_words(safe))

    safe_source = re.sub(r"[^A-Za-z0-9_.:-]", "_", source)[:60] or "untrusted"
    wrapped = (
        f'<<<UNTRUSTED_INPUT source="{safe_source}">>>\n'
        f"{safe}\n"
        "<<<END_UNTRUSTED_INPUT>>>"
    )
    flags = tuple(sorted({finding.code for finding in findings}))
    return UntrustedEnvelope(
        wrapped=wrapped,
        content=safe,
        flags=flags,
        findings=tuple(findings),
    )
