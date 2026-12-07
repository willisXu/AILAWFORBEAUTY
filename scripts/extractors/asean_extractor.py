"""
ASEAN PDF Extractor

從《ASEAN Cosmetic Directive》(ACD) 附錄 PDF 中提取法規數據。

數據來源：
- Annexes of the ASEAN Cosmetic Directive（ASEAN Cosmetic Committee 發布，
  由新加坡 HSA 鏡射：https://file.go.gov.sg/annexes-of-the-asean-cosmetic-directive.pdf）
- 單一 PDF 內含全部附錄；每頁的頁首註明所屬附錄，故依頁首而非頁碼切分：
  * Annex II  – 禁用物質   (Substances | CAS Number | Ref. No)
  * Annex III – 限用物質   (Ref No | Substance/CAS No | Field of application |
                           Maximum authorised concentration | Other limitations | Label warnings)
  * Annex IV  – 准用著色劑 (Colour Index | Colour | Field of application 1-4 | Other limitations)
  * Annex VI  – 准用防腐劑 (Reference | Substance | Maximum concentration | Limitations | Label)
  * Annex VII – 准用防曬劑 (Reference | Substance | Maximum concentration | Limitations | Label)

提取方式：
  pdfplumber 的 extract_tables() 會把表格邊框的細微錯位當成額外的空白欄位，並把
  跨行的 CAS 號切成兩格，因此這裡直接讀取頁面的表格框線：
  - 垂直框線（聚類後）決定欄位邊界；
  - 覆蓋表格寬度一半以上的水平框線決定列邊界（只覆蓋單一欄位的內部框線忽略，
    這樣跨行的儲存格會留在同一列）；
  - 每個字元依其中心點落入哪個儲存格歸位，再依基線組成文字行；
  - 下一行的第一個字放不進上一行剩餘寬度時，視為自動換行並接回同一段；
    放得進去卻仍換行的，才是文件中真正的分行（化學名 / INCI 名 / CAS 分列）。
  Ref. No 為空的列視為上一列的延續（跨頁斷行）。
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .base_extractor import BasePDFExtractor, json_equal_ignoring_timestamps

SOURCE_URL = "https://file.go.gov.sg/annexes-of-the-asean-cosmetic-directive.pdf"

CAS_PATTERN = re.compile(r"(?<![\d-])\d{2,7}-\d{2}-\d(?![\d-])")
PERCENT_PATTERN = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
# Annex III pages print "Release Version: 2026-1, 22nd June 2026" instead of "Version No.: ..."
VERSION_PATTERN = re.compile(
    r"(?:Version\s*No\.?|Release\s*Version)\s*:\s*(\d{4}-\d+)\s*,\s*(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})"
)
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}

# Rows that only mark a deleted / moved / blank entry
# ("Entry deleted", "Entries 12-14 moved", "Moved or Deleted (See Ref. No. 1067)")
PLACEHOLDER_PATTERN = re.compile(
    r"^\s*(?:entr(?:y|ies)\b.*\b(?:deleted|blank|moved)\b|(?:moved\s+or\s+)?deleted\b)", re.IGNORECASE
)

# Header cells (any annex)
HEADER_CELL_PATTERN = re.compile(
    r"^(?:substances?|cas\s*number|ref\.?\s*no\b.*|reference\s*number|substance\s*/\s*cas.*|"
    r"colour\s*index.*|colour|field\s*of\s*application.*|restrictions|conditions\s*of\s*use.*|"
    r"maximum\s*authori[sz]ed.*|other\s*limitations.*|limitations\s*and.*)$",
    re.IGNORECASE | re.DOTALL,
)

# Lines in a substance cell that only carry CAS references ("CAS No 50-00-0", "(CAS No: 1-2-3)", "123-45-6 /")
CAS_LINE_PATTERN = re.compile(
    r"^[\s\(\[]*(?:cas\s*)?(?:nos?\.?\s*:?\s*)?[\d\-\s/,;\(\)\[\]+]*\d{2,7}-\d{2}-\d[\d\-\s/,;\(\)\[\]+]*$",
    re.IGNORECASE,
)
# "CAS", "CAS No.", "CAS Nos", "(INCI)" on a line of their own
LABEL_ONLY_PATTERN = re.compile(r"^[\s\(\[]*(?:cas(?:\s*nos?\.?)?\s*:?|inci(?:\s*name)?\s*:?)[\s\)\]]*$", re.IGNORECASE)

# Country / scope notes written into the substance column
NOTE_PATTERN = re.compile(
    r"^(?:except\b|exceptions?\b|only\b|not\s+(?:permitted|to\s+be|for)\b|allowed\b|permitted\b|"
    r"for\s+(?:use|non)\b|see\s+also\b|"
    r"(?:singapore|indonesia|malaysia|thailand|philippines|viet\s*nam|brunei|myanmar|cambodia|lao\b|laos)\b)",
    re.IGNORECASE,
)

# A line that starts a new name: digit locants, a hyphen, then a capitalised word
# ('2-Chloro-6-ethylamino-4-nitrophenol', '4-Chlororesorcinol', '2,5-Diaminotoluene')
NEW_NAME_PATTERN = re.compile(r"^\d+(?:,\d+)*-[A-Z][a-z]")

# Chemical locant prefixes that legitimately start a new name with a lower-case letter
LOCANT_PREFIX_PATTERN = re.compile(
    r"^(?:[nopmdl]|dl|tert|sec|iso|cis|trans|alpha|beta|gamma|omega|alfa|bis|tris|poly|mono|di|tri|"
    r"tetra|penta|hexa|hepta|octa|nona|deca|α|β|γ)-", re.IGNORECASE
)

CONNECTOR_WORDS = {
    "and", "or", "of", "with", "the", "in", "no", "no.", "its", "their", "as", "for",
    "from", "by", "to", "including", "a", "an", "than", "under", "on", "when", "used",
}

# Single-token lines that complete the name on the line above ("... Aminophenol" / "HCl")
SALT_SUFFIXES = {
    "hcl", "hbr", "hi", "sulfate", "sulphate", "hydrochloride", "dihydrochloride", "hydrobromide",
    "nitrate", "acetate", "phosphate", "chloride", "bromide", "mesylate", "tosylate", "nano",
    "sodium", "potassium", "disodium", "dipotassium",
}

GROUP_WORDS = re.compile(
    r"\b(?:and\s+(?:its|their)|salts\s+of|esters\s+of|mixture\s+of|derivatives)\b|^inorganic\b", re.IGNORECASE
)

COLORANT_FIELDS = {
    1: "allowed in all cosmetic products",
    2: "allowed in all cosmetic products except those applied in the vicinity of the eyes",
    3: "allowed exclusively in cosmetic products intended not to come into contact with mucous membranes",
    4: "allowed exclusively in cosmetic products intended to come into contact only briefly with the skin",
}


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _cluster(values: List[float], tol: float) -> List[float]:
    """Cluster sorted 1-D values; return the mean of every cluster."""
    clusters: List[List[float]] = []
    for value in sorted(values):
        if clusters and value - clusters[-1][-1] <= tol:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(c) / len(c) for c in clusters]


def _coverage(intervals: List[Tuple[float, float]]) -> float:
    """Total length covered by the union of intervals."""
    total = 0.0
    current: Optional[Tuple[float, float]] = None
    for start, end in sorted(intervals):
        if current is None or start > current[1]:
            if current is not None:
                total += current[1] - current[0]
            current = (start, end)
        else:
            current = (current[0], max(current[1], end))
    if current is not None:
        total += current[1] - current[0]
    return total


def _page_grid(page) -> Optional[Dict[str, Any]]:
    """
    Derive table geometry from the page's ruling lines.

    Returns {"xs": [column boundaries], "ys": [row boundaries]} or None when the
    page carries no table.
    """
    horizontals: List[Tuple[float, float, float]] = []  # (y, x0, x1)
    verticals: List[Tuple[float, float, float]] = []    # (x, top, bottom)
    for obj in list(page.rects) + list(page.lines):
        width = obj["x1"] - obj["x0"]
        height = obj["bottom"] - obj["top"]
        if width > 15 and height <= 2.5:
            horizontals.append(((obj["top"] + obj["bottom"]) / 2, obj["x0"], obj["x1"]))
        elif height > 6 and width <= 2.5:
            verticals.append(((obj["x0"] + obj["x1"]) / 2, obj["top"], obj["bottom"]))

    if len(horizontals) < 2 or len(verticals) < 2:
        return None

    table_top = min(y for y, _, _ in horizontals)
    table_bottom = max(y for y, _, _ in horizontals)
    table_height = table_bottom - table_top
    if table_height <= 0:
        return None

    # Column boundaries: vertical rules that span a meaningful part of the table
    x_clusters = _cluster([x for x, _, _ in verticals], tol=2.0)
    xs: List[float] = []
    for cx in x_clusters:
        spans = [(t, b) for x, t, b in verticals if abs(x - cx) <= 2.0]
        if _coverage(spans) >= 0.2 * table_height:
            xs.append(cx)
    xs = [x for i, x in enumerate(xs) if i == 0 or x - xs[i - 1] > 4]  # drop doubled edges
    if len(xs) < 2:
        return None

    table_width = xs[-1] - xs[0]

    # Row boundaries: horizontal rules covering at least half the table width
    y_clusters = _cluster([y for y, _, _ in horizontals], tol=2.0)
    ys: List[float] = []
    for cy in y_clusters:
        spans = [(x0, x1) for y, x0, x1 in horizontals if abs(y - cy) <= 2.0]
        if _coverage(spans) >= 0.5 * table_width:
            ys.append(cy)
    ys = [y for i, y in enumerate(ys) if i == 0 or y - ys[i - 1] > 3]
    if len(ys) < 2:
        return None

    # For every row boundary: which columns actually carry a rule there. A column
    # without one has a cell that spans the boundary (e.g. a Ref. No shared by two rows).
    row_rules: List[List[bool]] = []
    for cy in ys:
        spans = [(x0, x1) for y, x0, x1 in horizontals if abs(y - cy) <= 2.0]
        flags = []
        for left, right in zip(xs, xs[1:]):
            clipped = [(max(x0, left), min(x1, right)) for x0, x1 in spans if min(x1, right) > max(x0, left)]
            flags.append(_coverage(clipped) >= 0.5 * (right - left))
        row_rules.append(flags)

    return {"xs": xs, "ys": ys, "row_rules": row_rules}


# Glyphs of the Symbol font come out of the PDF as private-use code points
# (U+F000 + the Symbol encoding byte); map the ones the annexes use.
SYMBOL_FONT_GLYPHS = {
    "": "α", "": "β", "": "γ", "": "δ", "": "ε",
    "": "λ", "": "μ", "": "π", "": "σ", "": "ω",
    "": "≤", "": "≥", "": "±", "": "°", "": "×",
    "": "•", "": "→", "": "Δ", "": "Ω",
}


def _char_text(char: Dict[str, Any]) -> str:
    """A character's text with Symbol-font private-use glyphs mapped to Unicode."""
    text = char["text"]
    if text in SYMBOL_FONT_GLYPHS and "symbol" in str(char.get("fontname", "symbol")).lower():
        return SYMBOL_FONT_GLYPHS[text]
    return text


def _line_text(chars: List[Dict[str, Any]], size: float) -> str:
    """Join one baseline's characters, inserting spaces at word gaps."""
    chars = sorted(chars, key=lambda c: c["x0"])
    gap_threshold = max(1.5, 0.15 * size)
    parts: List[str] = []
    previous = None
    for char in chars:
        if previous is not None and char["x0"] - previous["x1"] > gap_threshold:
            parts.append(" ")
        parts.append(_char_text(char))
        previous = char
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _cell_lines(chars: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], float]:
    """
    Group a cell's characters into text lines.

    * sub/superscript characters (footnote markers) are dropped;
    * characters are grouped by baseline; two runs printed on top of each other
      (overlapping edits) stay separate lines instead of interleaving;
    * whitespace-only lines are kept as blank paragraph separators.

    Returns (lines, median font size). Each line carries top, x0, x1, text,
    first_word_width and blank.
    """
    if not chars:
        return [], 0.0
    sizes = sorted(c["size"] for c in chars)
    median = sizes[len(sizes) // 2]
    body = [c for c in chars if c["size"] > 0.8 * median] or chars

    body.sort(key=lambda c: (c["top"], c["x0"]))
    runs: List[Dict[str, Any]] = []
    for char in body:
        if runs and abs(char["top"] - runs[-1]["top"]) <= 0.6:
            runs[-1]["chars"].append(char)
        else:
            runs.append({"top": char["top"], "chars": [char]})

    lines: List[Dict[str, Any]] = []
    for run in runs:
        x0 = min(c["x0"] for c in run["chars"])
        x1 = max(c["x1"] for c in run["chars"])
        bottom = max(c["bottom"] for c in run["chars"])
        whitespace_only = all(c["text"].isspace() for c in run["chars"])
        if lines:
            last = lines[-1]
            close = abs(run["top"] - last["top"]) <= 0.45 * median
            # raised footnote markers set in the body size still overlap the line vertically
            overlap_v = min(bottom, last["bottom"]) - max(run["top"], last["top"])
            raised = overlap_v >= 0.4 * min(bottom - run["top"], last["bottom"] - last["top"])
            if whitespace_only and (close or raised):
                continue  # a stray space on the same line: never a paragraph break
            overlaps_h = x0 < last["x1"] - 1 and x1 > last["x0"] + 1
            tiny = (x1 - x0) < 2 * median  # a raised footnote digit, not a second text run
            if not whitespace_only and (close or raised) and (not overlaps_h or tiny):
                last["chars"].extend(run["chars"])
                last["x0"], last["x1"] = min(last["x0"], x0), max(last["x1"], x1)
                last["bottom"] = max(last["bottom"], bottom)
                continue
        lines.append({"top": run["top"], "bottom": bottom, "chars": list(run["chars"]), "x0": x0, "x1": x1})

    gap_threshold = max(1.5, 0.15 * median)
    for line in lines:
        ordered = sorted(line["chars"], key=lambda c: c["x0"])
        line["text"] = _line_text(ordered, median)
        line["blank"] = not line["text"]
        visible = [c for c in ordered if not c["text"].isspace()]
        if not visible:
            line["first_word_width"] = 0.0
            line["x1"] = line["x0"]
            continue
        line["x0"], line["x1"] = visible[0]["x0"], max(c["x1"] for c in visible)
        first_word = [visible[0]]
        for previous, current in zip(visible, visible[1:]):
            if current["x0"] - previous["x1"] > gap_threshold:
                break
            first_word.append(current)
        line["first_word_width"] = first_word[-1]["x1"] - first_word[0]["x0"]
    return lines, median


def _wrap_pitch(cells: List[Tuple[List[Dict[str, Any]], float]]) -> Optional[float]:
    """Most common distance between consecutive text lines on a page (the soft-wrap pitch)."""
    gaps: Dict[float, int] = {}
    for lines, _ in cells:
        visible = [line for line in lines if not line["blank"]]
        for a, b in zip(visible, visible[1:]):
            gap = round((b["top"] - a["top"]) * 2) / 2
            if gap > 0:
                gaps[gap] = gaps.get(gap, 0) + 1
    if not gaps:
        return None
    return min(gaps, key=lambda g: (-gaps[g], g))


def _join_lines(lines: List[Dict[str, Any]], median: float, text_edge: float, pitch: Optional[float]) -> str:
    """
    Join a cell's lines into text, re-joining soft wraps.

    A line break is kept (paragraph) when a blank line separates the lines, when
    the vertical gap is clearly larger than the page's wrap pitch, or when the
    next line's first word would have fitted at the end of the previous line
    (text_edge is the right edge of the column's text area). Everything else is
    a soft wrap and is joined back.
    """
    text = ""
    previous: Optional[Dict[str, Any]] = None
    hard_break = False
    for line in lines:
        if line["blank"]:
            hard_break = True
            continue
        if previous is None:
            text = line["text"]
        else:
            gap = line["top"] - previous["top"]
            wide_gap = pitch is not None and gap > 1.2 * pitch
            fits = previous["x1"] + 0.3 * median + line["first_word_width"] <= text_edge + 0.5
            # "p-Methylaminophenol" / "p-Methylaminophenol sulphate": a salt variant, not a wrap
            first_word = line["text"].split()[0].lower()
            variant = line["text"].lower().startswith(previous["text"].lower()) or (
                len(first_word) >= 8 and previous["text"].split()[0].lower() == first_word
            )
            if hard_break or wide_gap or fits or variant:
                text += "\n" + line["text"]
            elif text.endswith("-") and re.match(r"[a-z0-9\(\[]", line["text"]):
                text += line["text"]
            else:
                text += " " + line["text"]
        previous = line
        hard_break = False
    return text


def _cells_from_page(page, grid: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Assign every character to a grid cell by its centre and rebuild cell text.

    Returns one dict per row: {"cells": [...], "rules_above": [...], "rules_below": [...]}
    where the rule flags say, per column, whether a ruling line bounds the row.
    """
    xs, ys = grid["xs"], grid["ys"]
    n_cols, n_rows = len(xs) - 1, len(ys) - 1
    buckets: List[List[List[Any]]] = [[[] for _ in range(n_cols)] for _ in range(n_rows)]

    for char in page.chars:
        cx = (char["x0"] + char["x1"]) / 2
        cy = (char["top"] + char["bottom"]) / 2
        if cx < xs[0] or cx > xs[-1] or cy < ys[0] or cy > ys[-1]:
            continue
        col = next((i for i in range(n_cols) if xs[i] <= cx < xs[i + 1]), n_cols - 1)
        row = next((i for i in range(n_rows) if ys[i] <= cy < ys[i + 1]), n_rows - 1)
        buckets[row][col].append(char)

    cells = [[_cell_lines(cell_chars) for cell_chars in row_chars] for row_chars in buckets]
    pitch = _wrap_pitch([cell for row in cells for cell in row])

    # Right edge of each column's text area: the widest line seen in the column on
    # this page, but never narrower than the cell border minus a default padding.
    edges: List[float] = []
    for col in range(n_cols):
        widest = max(
            (line["x1"] for row in cells for line in row[col][0] if not line["blank"]),
            default=0.0,
        )
        edges.append(max(widest, xs[col + 1] - 6.0))

    rows: List[Dict[str, Any]] = []
    for index, row in enumerate(cells):
        rows.append({
            "cells": [_join_lines(lines, median, edges[col], pitch) for col, (lines, median) in enumerate(row)],
            "rules_above": grid["row_rules"][index],
            "rules_below": grid["row_rules"][index + 1],
        })
    return rows


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _is_header_row(cells: List[str]) -> bool:
    non_empty = [c.strip() for c in cells if c and c.strip()]
    if not non_empty:
        return True
    if all(re.fullmatch(r"[A-Fa-f1-4]", c) for c in non_empty):
        return True
    return any(HEADER_CELL_PATTERN.match(c.replace("\n", " ").strip()) for c in non_empty)


def _normalise_cas_text(text: str) -> str:
    """Repair CAS numbers broken by typography: en dashes, spaces after hyphens, line wraps."""
    text = re.sub(r"[‐‑‒–—−]", "-", text or "")
    text = re.sub(r"(?<=\d)-\s*\n\s*(?=\d)", "-", text)
    text = re.sub(r"(?<=\d)-\s+(?=\d)", "-", text)
    text = re.sub(r"(?<=\d)\s+-(?=\d)", "-", text)
    return text


def _join_wrapped_lines(text: str) -> str:
    """Flatten a cell to one line (hyphen-broken tokens re-joined)."""
    lines = [line.strip() for line in (text or "").split("\n") if line.strip()]
    if not lines:
        return ""
    joined = lines[0]
    for line in lines[1:]:
        if joined.endswith("-") and re.match(r"[a-z0-9\(\[]", line):
            joined += line
        else:
            joined += " " + line
    return joined


def _segment_lines(text: str) -> List[str]:
    """
    Split a multi-line cell into logical segments.

    Soft wraps were already re-joined geometrically; this handles manual line
    breaks that still continue a phrase: the previous line ends with a comma,
    open bracket, slash or connector word, or the line starts with a lower-case
    letter (unless that is a chemical locant prefix) or a closing bracket.
    """
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    segments: List[str] = []
    for line in lines:
        if not segments:
            segments.append(line)
            continue
        previous = segments[-1]
        words = previous.split()
        last_word = words[-1].lower() if words else ""
        # A CAS-index style name ends in a hyphen on its own line ('Phenol, 2-Chloro-6-
        # (ethylamino)-4-nitro-'); the glossary name that follows starts with a locant
        # and a capital ('2-Chloro-6-ethylamino-4-nitrophenol') and is not a continuation.
        new_name = bool(NEW_NAME_PATTERN.match(line))
        hyphen_break = previous.endswith("-") and bool(re.match(r"[a-z0-9\(\[]", line)) and not new_name
        bullet = bool(BULLET_PATTERN.match(line)) and line != line.lstrip("-•▪·–— ")
        continues = not bullet and (
            hyphen_break
            or previous.endswith((",", "(", "[", "/", ";", ":"))
            or last_word in CONNECTOR_WORDS
            or (line[0].islower() and not LOCANT_PREFIX_PATTERN.match(line))
            or line[0] in ")]"
            or line.lower().strip("()") in SALT_SUFFIXES
        )
        if continues:
            segments[-1] = previous + line if hyphen_break else previous + " " + line
        else:
            segments.append(line)
    return segments


def _extract_cas_list(text: str) -> List[str]:
    """All CAS numbers in a cell, in document order, without duplicates."""
    joined = _join_wrapped_lines(_normalise_cas_text(text))
    found: List[str] = []
    for match in CAS_PATTERN.findall(joined):
        if match not in found:
            found.append(match)
    return found


def _strip_footnote_markers(text: str) -> str:
    """Remove footnote markers and the artefacts a dropped superscript leaves behind."""
    text = re.sub(r"\(\s*\d{1,2}(?:\.\d)?\s*[()]", "", text)   # (2), (2.1), "(7(" variants
    text = re.sub(r"\(\s*\(", "(", text)                         # "((" from a dropped digit
    text = re.sub(r"\(\s*\)", "", text)                          # "( )"
    text = re.sub(r"[ \t]*\((?=[ \t]*(?:\n|$))", "", text)       # dangling "(" at line end
    return text


def _strip_cas_references(text: str) -> str:
    """Remove CAS numbers and their 'CAS No' labels from a substance cell."""
    text = _strip_footnote_markers(_normalise_cas_text(text))
    kept: List[str] = []
    for line in text.split("\n"):
        if CAS_LINE_PATTERN.match(line) or LABEL_ONLY_PATTERN.match(line):
            continue
        kept.append(line)
    cleaned = "\n".join(kept)
    marker = "\x00"
    # "paraben(CAS" at a line end whose number sits on the next (already removed) line
    cleaned = re.sub(r"\(?[ \t]*\bcas\b[ \t]*(?:nos?\.?)?[ \t]*(?=\n|$)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\([ \t]*cas[ \t]*nos?\.?[ \t]*:?[ \t]*[^()\n]*?\d{2,7}-\d{2}-\d[^()\n]*?\)", marker, cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\(?[ \t]*cas[ \t]*nos?\.?[ \t]*:?[ \t]*(?:\d{2,7}-\d{2}-\d[ \t]*[/,;]?[ \t]*)+\)?", marker, cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"cas[ \t]*nos?\.?[ \t]*:?", marker, cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?<![\d-])\d{2,7}-\d{2}-\d(?![\d-])", marker, cleaned)
    # Separators left dangling in front of a removed CAS at the end of a line
    cleaned = re.sub(r"[ \t]*[,;/+]*[ \t]*(?:\x00[ \t]*[,;/+]*[ \t]*)+(?=\n|$)", "", cleaned)
    cleaned = cleaned.replace(marker, " ")
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    lines = [re.sub(r"^[ \t]*[/,;+]+[ \t]*", "", line).strip() for line in cleaned.split("\n")]
    return "\n".join(line for line in lines if line)


BULLET_PATTERN = re.compile(r"^[\s\-–—•▪·]+")


def _clean_name(name: str) -> str:
    name = re.sub(r"^\s*inci\s*name\s*:\s*", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\s*\((?:INN|ISO|INCI|\+)\)", "", name)        # (INN), (ISO), (INCI), (+)
    name = re.sub(r"\(\s*\d{1,2}(?:\.\d)?\s*[()]", "", name)     # footnote markers (2) / (2.1) / (7(
    name = re.sub(r"\(\s*\)", "", name)
    name = BULLET_PATTERN.sub("", name)                           # leading bullets / dashes
    name = re.sub(r"^\(?[a-d]\)\s+(?=\S)", "", name)               # list markers "(a) ", "b) "
    name = re.sub(r"\s+", " ", name).strip(" ,;/:")
    name = re.sub(r"\s+-$", "", name)
    name = re.sub(r"^(?:No\.\s*|No\s+)+|(?:\s+No\.?\s*[)\]]*)+$", "", name)   # "CAS No." leftovers
    if name.startswith("(") and name.endswith(")") and name.count("(") == 1:
        name = name[1:-1].strip()
    name = name.strip(" ,;/:")
    if len(re.findall(r"[A-Za-zͰ-Ͽ]", name)) < 3:   # "No. )", "( )" leftovers
        return ""
    return name


def _parse_substance_cell(text: str) -> Tuple[List[str], List[str], List[str], List[str]]:
    """
    Return (name segments, CAS numbers, note segments, list items) for a substance cell.

    List items are bullet lines ("- Lippia citriodora absolute"); they are kept as
    synonyms but never chosen as the record's primary name.
    """
    cas_list = _extract_cas_list(text)
    names: List[str] = []
    notes: List[str] = []
    list_items: List[str] = []
    for segment in _segment_lines(_strip_cas_references(text)):
        is_bullet = bool(BULLET_PATTERN.match(segment)) and segment.strip() != segment.strip("-•▪· ")
        is_heading = segment.rstrip().endswith(":")   # "Related Verbena absolutes:"
        cleaned = _clean_name(segment)
        if not cleaned or LABEL_ONLY_PATTERN.match(cleaned):
            continue
        if NOTE_PATTERN.match(cleaned) or is_heading:
            notes.append(cleaned)
        elif is_bullet:
            list_items.append(cleaned)
        elif cleaned.lower() not in {n.lower() for n in names}:
            names.append(cleaned)
    return names, cas_list, notes, list_items


def _name_like(segment: str) -> bool:
    """True for a segment that reads like a glossary (INCI) name rather than IUPAC text."""
    if len(segment) < 3 or len(segment) > 80 or segment.endswith(":"):
        return False
    if segment[0] in "([" or (segment[0].islower() and not LOCANT_PREFIX_PATTERN.match(segment)):
        return False
    if re.search(r"[;\[\]′’]|\d-\d|,\s+\d| / ", segment) or segment.count(",") > 2:
        return False
    if GROUP_WORDS.search(segment) or re.search(r"\b(?:annex|reference\s+number|in\s+this)\b", segment, re.IGNORECASE):
        return False
    return True


def _choose_inci(names: List[str]) -> Tuple[str, List[str]]:
    """
    Pick the record's INCI_Name from the substance segments.

    The annexes list the chemical name first and the glossary (INCI) name last;
    a group heading ("X and its salts") followed by a list of members keeps the
    heading. Everything else is returned as synonyms.
    """
    if not names:
        return "", []
    explicit = [n for n in names if re.match(r"^\s*inci\s*name", n, re.IGNORECASE)]
    heading = names[0]
    iupac_heading = bool(re.search(r"[\[\]’′]|\d-\d|\)bis|\(\d|\d\(", heading))
    # A short glossary name that the heading already quotes ("(Benzophenone-4) and its
    # sodium salt" + "Benzophenone-4") is the INCI name, not a list member
    alias_repeated = any(
        _name_like(n) and len(n) <= 30 and n.split()[0].lower() in heading.lower()
        for n in names[1:]
    )
    if explicit:
        chosen = _clean_name(explicit[-1])
    elif len(names) >= 3 and GROUP_WORDS.search(heading) and not iupac_heading and not alias_repeated:
        chosen = heading
    else:
        # "Genisteol; 4',5,7-Trihydroxyisoflavone; Genistein" -> the parts are alternatives
        parts = [p.strip() for n in names for p in n.split(";") if p.strip()]
        candidates = [p for p in parts if _name_like(p)]
        chosen = candidates[-1] if candidates else names[0]
    synonyms: List[str] = []
    for n in names:
        for part in (p.strip() for p in n.split(";")):
            if part and part.lower() != chosen.lower() and part not in synonyms:
                synonyms.append(part)
    return chosen, synonyms


def _percent_bounds(text: str) -> Optional[Tuple[float, float]]:
    """
    (strictest, most permissive) case limit of a maximum-concentration cell,
    or None. Shares BasePDFExtractor.case_limits with the other extractors:
    one percentage per lettered / product-type case, restatements on another
    basis ('5.4% as zirconium') or for mixtures do not count as cases.
    """
    values = sorted(set(BasePDFExtractor.case_limits(text or "")))
    if not values:
        return None
    return values[0], values[-1]


def _set_limit(record: Dict[str, Any], bounds: Optional[Tuple[float, float]]) -> None:
    """
    max_conc_percent = ceiling (no listed product type allows more);
    min_conc_percent = strictest case when the cell lists several. Between the
    two the checker asks for verification against the per-type conditions.
    """
    if bounds is None:
        return
    lowest, highest = bounds
    record["max_conc_percent"] = highest
    if lowest < highest:
        record["min_conc_percent"] = lowest


def _flatten(text: str) -> str:
    """One-line display text for a cell, without footnote markers."""
    return re.sub(r"\s+", " ", _strip_footnote_markers(_join_wrapped_lines(text or ""))).strip()


def _conditions(parts: List[Tuple[str, str]]) -> str:
    return "; ".join(f"{label}: {_flatten(value)}" for label, value in parts if value and value.strip())


# ---------------------------------------------------------------------------
# Extractor
# ---------------------------------------------------------------------------

class ASEANExtractor(BasePDFExtractor):
    """ASEAN 化妝品指令附錄 PDF 提取器"""

    ANNEXES = {
        "prohibited": {
            "annex": "II",
            "name": "Annex II - Prohibited Substances",
            "header": re.compile(r"^annex\s+ii\b", re.IGNORECASE),
            "columns": 3,
            "ref_column": 2,
            "expected_range": (1300, 1800),
        },
        "restricted": {
            "annex": "III",
            "name": "Annex III - Restricted Substances",
            "header": re.compile(r"^annex\s+iii\b", re.IGNORECASE),
            "columns": 6,
            "ref_column": 0,
            "expected_range": (200, 600),
        },
        "colorants": {
            "annex": "IV",
            "name": "Annex IV - Colouring Agents",
            "header": re.compile(r"^annex\s+iv\b", re.IGNORECASE),
            "columns": 7,
            "ref_column": 0,
            "expected_range": (120, 200),
        },
        "preservatives": {
            "annex": "VI",
            "name": "Annex VI - Preservatives",
            "header": re.compile(r"^annex\s+vi\b", re.IGNORECASE),
            "columns": 5,
            "ref_column": 0,
            "expected_range": (40, 80),
        },
        "uv_filters": {
            "annex": "VII",
            "name": "Annex VII - UV Filters",
            "header": re.compile(r"^annex\s+vii\b", re.IGNORECASE),
            "columns": 5,
            "ref_column": 0,
            "expected_range": (25, 60),
        },
    }

    def __init__(self):
        super().__init__("ASEAN")

    # -- file discovery -----------------------------------------------------

    def select_pdf(self) -> Optional[Path]:
        pdf_files = self.find_pdf_files()
        if not pdf_files:
            return None
        annex_files = [p for p in pdf_files if "annexes" in p.name.lower()]
        return sorted(annex_files or pdf_files)[-1]

    # -- page classification --------------------------------------------------

    def classify_page(self, page) -> Optional[str]:
        """Return the table key for a page from its running header line."""
        text = page.extract_text() or ""
        first_line = next((line.strip() for line in text.split("\n") if line.strip()), "")
        # Longer annex numbers first so "Annex III" is not read as "Annex II"
        for key in ("uv_filters", "restricted", "preservatives", "colorants", "prohibited"):
            if self.ANNEXES[key]["header"].match(first_line):
                return key
        return None

    @staticmethod
    def read_version(text: str) -> Tuple[Optional[str], Optional[str]]:
        """Return (version, ISO date) from a 'Version No.: 2026-1, 22nd June 2026' footer."""
        match = VERSION_PATTERN.search(text or "")
        if not match:
            return None, None
        version, day, month, year = match.groups()
        month_number = MONTHS.get(month.lower())
        date = f"{year}-{month_number:02d}-{int(day):02d}" if month_number else None
        return version, date

    # -- main entry point -------------------------------------------------------

    def extract(self) -> Dict[str, Any]:
        pdf_path = self.select_pdf()
        if pdf_path is None:
            print(f"❌ 未找到PDF文件: {self.raw_data_dir}")
            return {}
        print(f"📄 處理文件: {pdf_path.name}")

        try:
            import pdfplumber
        except ImportError:
            print("❌ 需要 pdfplumber: pip install pdfplumber")
            return {}

        raw_rows: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {key: [] for key in self.ANNEXES}
        pages_by_table: Dict[str, List[int]] = {key: [] for key in self.ANNEXES}
        column_warnings: List[str] = []
        annex_versions: Dict[str, Dict[str, Optional[str]]] = {}
        document_version, document_date = None, None

        with pdfplumber.open(str(pdf_path)) as pdf:
            print(f"   共 {len(pdf.pages)} 頁")
            for index, page in enumerate(pdf.pages):
                page_number = index + 1
                text = page.extract_text() or ""
                if document_version is None:
                    document_version, document_date = self.read_version(text)

                table_key = self.classify_page(page)
                if table_key is None:
                    continue

                version, date = self.read_version(text)
                if version and table_key not in annex_versions:
                    annex_versions[table_key] = {"version": version, "date": date}

                grid = _page_grid(page)
                if grid is None:
                    continue

                expected_columns = self.ANNEXES[table_key]["columns"]
                if len(grid["xs"]) - 1 != expected_columns:
                    column_warnings.append(
                        f"page {page_number} ({table_key}): {len(grid['xs']) - 1} columns, expected {expected_columns}"
                    )
                    continue

                pages_by_table[table_key].append(page_number)
                for row in _cells_from_page(page, grid):
                    if not _is_header_row(row["cells"]):
                        raw_rows[table_key].append((page_number, row))

                if page_number % 25 == 0:
                    print(f"   已掃描到第 {page_number} 頁...")

        for warning in column_warnings:
            print(f"   ⚠️  欄位數不符，略過: {warning}")

        tables: Dict[str, Any] = {}
        for key, config in self.ANNEXES.items():
            merged = self._merge_continuations(
                raw_rows[key], config["ref_column"],
                cas_column=1 if key == "prohibited" else None,
            )
            builder = getattr(self, f"_build_{key}")
            ingredients, skipped = builder(merged)
            ingredients = self._dedupe(ingredients)
            count = len(ingredients)
            low, high = config["expected_range"]
            status = "completed" if low <= count <= high else "completed_count_out_of_range"
            pages = pages_by_table[key]
            if status != "completed":
                print(f"   ⚠️  {config['name']}: {count} 條，預期 {low}-{high}")
            else:
                print(f"   ✓ {config['name']}: {count} 條 (pages {pages[0] if pages else '-'}-{pages[-1] if pages else '-'}, "
                      f"{skipped} placeholder rows skipped)")
            tables[key] = {
                "table_name": config["name"],
                "annex": config["annex"],
                "legal_basis": f"Annex {config['annex']}",
                "pages": pages,
                "annex_version": annex_versions.get(key, {}).get("version"),
                "annex_version_date": annex_versions.get(key, {}).get("date"),
                "expected_range": list(config["expected_range"]),
                "placeholder_rows_skipped": skipped,
                "ingredients_count": count,
                "ingredients": ingredients,
                "extraction_status": status,
            }

        total = sum(t["ingredients_count"] for t in tables.values())
        print(f"\n✓ 提取完成，共 {total} 條記錄")

        self.write_rules_file(tables["prohibited"]["ingredients"], document_version, document_date)

        output = {
            "jurisdiction": "ASEAN",
            "source": "ASEAN Cosmetic Committee - Annexes of the ASEAN Cosmetic Directive",
            "source_url": SOURCE_URL,
            "regulation": "ASEAN Cosmetic Directive (ACD)",
            "pdf_path": str(pdf_path),
            "metadata": self.create_metadata(
                total_ingredients=total,
                source="ASEAN Cosmetic Committee - Annexes of the ASEAN Cosmetic Directive (HSA Singapore mirror)",
                source_url=SOURCE_URL,
                regulation="ASEAN Cosmetic Directive (ACD)",
                release_version=document_version,
                published_at=document_date,
                effective_date=document_date,
                annex_versions=annex_versions,
                column_warnings=column_warnings,
            ),
            "tables": tables,
        }
        self.save_json(output, "extracted_latest.json")
        return output

    # -- legacy rules file -------------------------------------------------------------

    def write_rules_file(self, prohibited: List[Dict[str, Any]], version: Optional[str],
                         published_at: Optional[str]) -> Path:
        """
        Regenerate data/rules/ASEAN/latest.json (legacy clause schema) from Annex II.

        The frontend merges this file with the parsed V2 tables; it only ever held
        "banned" clauses for ASEAN, so only Annex II is written here.
        """
        import hashlib
        from datetime import datetime

        clauses: List[Dict[str, Any]] = []
        seen_ids: Dict[str, int] = {}
        ingredients: Dict[str, Dict[str, Any]] = {}
        for record in prohibited:
            reference = record["reference_number"] or f"p{record['page']}"
            clause_id = f"ASEAN-AII-{reference}"
            seen_ids[clause_id] = seen_ids.get(clause_id, 0) + 1
            if seen_ids[clause_id] > 1:
                clause_id = f"{clause_id}-{seen_ids[clause_id]}"
            name = record["INCI_Name"]
            cas = record["CAS_No"] or None
            clauses.append({
                "id": clause_id,
                "jurisdiction": "ASEAN",
                "annex": "II",
                "category": "banned",
                "ingredient_ref": name,
                "inci": name,
                "cas": cas,
                "substance_name": name,
                "conditions": "",
                "notes": "Listed in ASEAN Cosmetic Directive Annex II",
                "source_ref": f"ASEAN CD Annex II, Entry {reference}",
            })
            ingredients.setdefault(name, {
                "id": name,
                "inci": name,
                "cas": cas,
                "synonyms": list(record.get("Synonyms") or []),
                "family": {},
            })

        payload = json.dumps(clauses, ensure_ascii=False, sort_keys=True).encode("utf-8")
        rules = {
            "jurisdiction": "ASEAN",
            "version": version or datetime.utcnow().strftime("%Y%m%d"),
            "published_at": published_at,
            "effective_date": published_at,
            "fetched_at": datetime.utcnow().isoformat() + "Z",
            "source": "ASEAN Cosmetic Committee - Annexes of the ASEAN Cosmetic Directive (PDF)",
            "source_url": SOURCE_URL,
            "regulation": "ASEAN Cosmetic Directive (ACD)",
            "data_hash": hashlib.sha256(payload).hexdigest(),
            "statistics": {
                "total_ingredients": len(ingredients),
                "total_clauses": len(clauses),
                "banned": len(clauses),
                "restricted": 0,
                "allowed": 0,
            },
            "ingredients": list(ingredients.values()),
            "clauses": clauses,
        }
        rules_dir = Path("data/rules") / self.jurisdiction
        rules_dir.mkdir(parents=True, exist_ok=True)
        rules_path = rules_dir / "latest.json"
        # Keep an identical file (only fetched_at would move) so the extract workflow
        # does not commit timestamp noise and its rebase stays clean
        if rules_path.exists() and json_equal_ignoring_timestamps(rules_path, rules):
            print(f"✓ 法規檔內容未變，保留: {rules_path} ({len(clauses)} banned clauses)")
            return rules_path
        with open(rules_path, "w", encoding="utf-8") as handle:
            json.dump(rules, handle, ensure_ascii=False, indent=2)
        print(f"✓ 已重建法規檔: {rules_path} ({len(clauses)} banned clauses)")
        return rules_path

    # -- row handling --------------------------------------------------------------

    @staticmethod
    def _append_cells(target: List[str], extra: List[str]) -> None:
        for i, cell in enumerate(extra):
            if cell.strip():
                target[i] = f"{target[i]}\n{cell}" if target[i] else cell

    @classmethod
    def _merge_continuations(cls, rows: List[Tuple[int, Dict[str, Any]]], ref_column: int,
                             cas_column: Optional[int] = None) -> List[Tuple[int, List[str]]]:
        """
        Attach rows without a reference number to the row they belong to.

        * No ruling line in the Ref column above the row: the Ref cell spans down
          from the previous row -> append to the previous row.
        * No ruling line in the Ref column below the row: the Ref cell is shared
          with the next row -> prepend to the next row.
        * Otherwise the row is a page-break continuation of the previous row. In
          Annex II a continuation that names a new substance (upper-case start)
          with its own CAS number is kept as a separate row inheriting the Ref. No
          (multi-substance entries such as the nickel compounds); anything else is
          appended to the previous row.
        """
        merged: List[Tuple[int, List[str]]] = []
        carry: Optional[List[str]] = None
        for page, row in rows:
            cells = list(row["cells"])
            if carry is not None:
                combined = list(carry)
                cls._append_cells(combined, cells)
                cells, carry = combined, None
            if not any(c.strip() for c in cells):
                continue
            ref = cells[ref_column].strip() if ref_column < len(cells) else ""
            if ref or not merged:
                merged.append((page, cells))
                continue
            _, previous = merged[-1]
            if not row["rules_above"][ref_column]:
                cls._append_cells(previous, cells)
                continue
            if not row["rules_below"][ref_column]:
                carry = cells
                continue
            if cas_column is not None:
                substance = cells[0].strip()
                own_cas = bool(CAS_PATTERN.search(_normalise_cas_text(cells[cas_column]).replace("\n", "")))
                if substance and substance[0].isupper() and own_cas:
                    new_row = list(cells)
                    new_row[ref_column] = previous[ref_column]
                    merged.append((page, new_row))
                    continue
            cls._append_cells(previous, cells)
        if carry is not None and any(c.strip() for c in carry):
            merged.append((rows[-1][0], carry))
        return merged

    @staticmethod
    def _dedupe(ingredients: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen = set()
        unique: List[Dict[str, Any]] = []
        for ingredient in ingredients:
            # Same substance under two ACD reference numbers (e.g. Pentachloroethane
            # refs 264 and 1170) stays as two entries so every reference is represented
            key = (ingredient["INCI_Name"].lower(), ingredient.get("CAS_No") or "",
                   str(ingredient.get("reference_number") or ""))
            if key in seen:
                continue
            seen.add(key)
            unique.append(ingredient)
        return unique

    @staticmethod
    def _reference(cell: str) -> Tuple[str, str]:
        """Split a ref cell like '202\\n(226)' or '1a\\nSee also 1b' into (ACD ref, remainder)."""
        lines = [line.strip() for line in cell.split("\n") if line.strip()]
        if not lines:
            return "", ""
        first = lines[0].split()[0] if lines[0].split() else lines[0]
        remainder = " ".join([lines[0][len(first):].strip()] + lines[1:]).strip()
        return first, remainder

    @staticmethod
    def _base_record(name: str, cas_list: List[str], table: str, legal_basis: str,
                     reference: str, conditions: str, synonyms: List[str], page: int) -> Dict[str, Any]:
        record = {
            "INCI_Name": name,
            "ingredient_name": name,
            "CAS_No": cas_list[0] if cas_list else "",
            "cas_no": cas_list[0] if cas_list else "",
            "cas_all": cas_list,
            "Synonyms": synonyms,
            "reference_number": reference,
            "source_table": legal_basis,
            "table": table,
            "page": page,
        }
        if conditions:
            record["Conditions"] = conditions
            record["conditions"] = conditions
        return record

    # -- Annex II ---------------------------------------------------------------------

    def _build_prohibited(self, rows: List[Tuple[int, List[str]]]) -> Tuple[List[Dict[str, Any]], int]:
        ingredients, skipped = [], 0
        for page, (substance, cas_cell, ref_cell) in rows:
            reference, _ = self._reference(ref_cell)
            segments = [_clean_name(s) for s in _segment_lines(substance)]
            notes = [s for s in segments if s and NOTE_PATTERN.match(s)]
            name_parts = [s for s in segments if s and not NOTE_PATTERN.match(s)]
            name = re.sub(r"\s+", " ", " ".join(name_parts)).strip()
            if not name or PLACEHOLDER_PATTERN.match(name):
                skipped += 1
                continue
            cas_list = _extract_cas_list(cas_cell)
            if not cas_list:
                # Entries whose CAS column reads "-" or a note; keep any CAS written in the name
                cas_list = _extract_cas_list(substance)
            conditions = _conditions([
                ("CAS", " / ".join(cas_list) if len(cas_list) > 1 else ""),
                ("Note", "; ".join(notes)),
            ])
            # "(INCI: Isobutylparaben)" style aliases
            synonyms = [s.strip() for s in re.findall(r"\(\s*INCI\s*:\s*([^)]+)\)", name, re.IGNORECASE)]
            record = self._base_record(name, cas_list, "prohibited", "Annex II", reference, conditions, synonyms, page)
            record["cas_text"] = _flatten(cas_cell)
            ingredients.append(record)
        return ingredients, skipped

    # -- Annex III ------------------------------------------------------------------

    def _build_restricted(self, rows: List[Tuple[int, List[str]]]) -> Tuple[List[Dict[str, Any]], int]:
        ingredients, skipped = [], 0
        for page, (ref_cell, substance, field, max_conc, other_limits, label) in rows:
            reference, ref_note = self._reference(ref_cell)
            names, cas_list, notes, list_items = _parse_substance_cell(substance)
            if not names or PLACEHOLDER_PATTERN.match(names[0]):
                skipped += 1
                continue
            name, synonyms = _choose_inci(names)
            synonyms += [item for item in list_items if item not in synonyms]
            bounds = _percent_bounds(max_conc)
            if bounds is None:
                # Column D empty: every 'must not exceed X %' in the other-limitations text
                # is a case (free base / sulfate, or an 'Indonesia only' stricter value)
                found = []
                for match in re.finditer(r"must\s+not\s+exceed\s*(\d+(?:[.,]\d+)?)\s*%", other_limits or "", re.IGNORECASE):
                    try:
                        found.append(float(match.group(1).replace(",", ".")))
                    except ValueError:
                        continue
                if found:
                    bounds = (min(found), max(found))
            conditions = _conditions([
                ("Chemical name", "; ".join(synonyms)),
                ("Field of application", field),
                ("Maximum concentration", max_conc),
                ("Other limitations", other_limits),
                ("Label", label),
                ("Note", "; ".join(notes)),
                ("EU ref", ref_note),
            ])
            record = self._base_record(name, cas_list, "restricted", "Annex III", reference, conditions, synonyms, page)
            _set_limit(record, bounds)
            record["max_concentration_text"] = _flatten(max_conc)
            record["field_of_application"] = _flatten(field)
            record["other_limitations"] = _flatten(other_limits)
            record["label_warnings"] = _flatten(label)
            ingredients.append(record)
        return ingredients, skipped

    # -- Annex IV -------------------------------------------------------------------------

    def _build_colorants(self, rows: List[Tuple[int, List[str]]]) -> Tuple[List[Dict[str, Any]], int]:
        ingredients, skipped = [], 0
        for page, (ci_cell, colour, col1, col2, col3, col4, other_limits) in rows:
            raw_ci = _strip_footnote_markers(_flatten(ci_cell)).strip()
            ci_match = re.match(r"^(\d{5})\b", raw_ci)
            if ci_match:
                reference = ci_match.group(1)
                name = f"CI {reference}"
            else:
                name = _clean_name(raw_ci)
                if not name or PLACEHOLDER_PATTERN.match(name):
                    skipped += 1
                    continue
                reference = name
            fields = [n for n, cell in zip((1, 2, 3, 4), (col1, col2, col3, col4)) if cell.strip()]
            field_text = "; ".join(f"column {n} ({COLORANT_FIELDS[n]})" for n in fields)
            conditions = _conditions([
                ("Colour", colour),
                ("Field of application", field_text),
                ("Other limitations", other_limits),
            ])
            record = self._base_record(name, [], "colorants", "Annex IV", reference, conditions, [], page)
            record["colour"] = _flatten(colour)
            record["field_of_application"] = field_text
            record["other_limitations"] = _flatten(other_limits)
            simple_limit = re.match(r"^\s*(\d+(?:[.,]\d+)?)\s*%\s*max", _flatten(other_limits), re.IGNORECASE)
            if simple_limit:
                record["max_conc_percent"] = float(simple_limit.group(1).replace(",", "."))
            ingredients.append(record)
        return ingredients, skipped

    # -- Annex VI / VII ----------------------------------------------------------------------

    def _build_positive_list(self, rows: List[Tuple[int, List[str]]], table: str, legal_basis: str,
                             limits_label: str) -> Tuple[List[Dict[str, Any]], int]:
        ingredients, skipped = [], 0
        for page, (ref_cell, substance, max_conc, limits, label) in rows:
            reference, ref_note = self._reference(ref_cell)
            names, cas_list, notes, list_items = _parse_substance_cell(substance)
            if not names or PLACEHOLDER_PATTERN.match(names[0]):
                skipped += 1
                continue
            name, synonyms = _choose_inci(names)
            synonyms += [item for item in list_items if item not in synonyms]
            conditions = _conditions([
                ("Chemical name", "; ".join(synonyms)),
                ("Maximum concentration", max_conc),
                (limits_label, limits),
                ("Label", label),
                ("Note", "; ".join(notes + ([ref_note] if ref_note else []))),
            ])
            record = self._base_record(name, cas_list, table, legal_basis, reference, conditions, synonyms, page)
            _set_limit(record, _percent_bounds(max_conc))
            record["max_concentration_text"] = _flatten(max_conc)
            record["other_limitations"] = _flatten(limits)
            record["label_warnings"] = _flatten(label)
            ingredients.append(record)
        return ingredients, skipped

    def _build_preservatives(self, rows: List[Tuple[int, List[str]]]) -> Tuple[List[Dict[str, Any]], int]:
        return self._build_positive_list(rows, "preservatives", "Annex VI", "Limitations")

    def _build_uv_filters(self, rows: List[Tuple[int, List[str]]]) -> Tuple[List[Dict[str, Any]], int]:
        return self._build_positive_list(rows, "uv_filters", "Annex VII", "Other limitations")


if __name__ == "__main__":
    extractor = ASEANExtractor()
    result = extractor.run()
    if result:
        print("\n提取結果摘要:")
        print(f"總記錄數: {result['metadata']['total_ingredients']}")
