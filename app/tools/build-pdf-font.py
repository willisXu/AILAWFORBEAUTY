#!/usr/bin/env python3
"""
Build the subsetted CJK font that the PDF export embeds.

jsPDF ships only the 14 standard PDF fonts, none of which carry CJK glyphs, so
the bilingual rationale strings ("成分被禁用 Ingredient is banned ...") rendered
as garbage. This script produces src/lib/fonts/notoSansTC.ts: a base64 TTF
subset of Noto Sans TC (SIL Open Font License 1.1) that contains every
non-ASCII character found in the app's TypeScript sources, every CJK character
found in the Legal_Basis / source_ref fields of the data files (they end up in
the rationale text), Basic Latin, Latin-1 Supplement and common punctuation.

Usage (from the repository root or app/):

    python3 app/tools/build-pdf-font.py /path/to/NotoSansTC[wght].ttf

The source font is the variable TTF published by Google Fonts:
https://github.com/google/fonts/blob/main/ofl/notosanstc/NotoSansTC%5Bwght%5D.ttf
It is instanced at wght=400 (Regular) before subsetting. Requirements:
pip install fonttools brotli.
"""

from __future__ import annotations

import base64
import io
import json
import re
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

APP_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_DIR.parent
OUTPUT = APP_DIR / "src" / "lib" / "fonts" / "notoSansTC.ts"

# Unicode ranges always included (inclusive).
BASE_RANGES = [
    (0x0020, 0x007E),  # Basic Latin
    (0x00A0, 0x00FF),  # Latin-1 Supplement (é, ß, °, µ, ×, ...)
    (0x0370, 0x03FF),  # Greek (α-Tocopherol, β-Carotene, γ, μ in uploaded ingredient names)
    (0x2010, 0x2027),  # dashes, quotes, bullets, ellipsis
    (0x2030, 0x203A),  # per mille, primes, guillemets
    (0x3000, 0x303F),  # CJK symbols and punctuation (、。「」【】)
    (0xFF01, 0xFF5E),  # fullwidth ASCII variants (，：（）％)
]

# Individual symbols used in the UI / rationale strings.
EXTRA_CHARS = "≤≥≠±×÷∞⊗✓✗⚠■□▪●○▲▼→←↑↓①②③④⑤⑥⑦⑧⑨⑩"

NON_ASCII = re.compile(r"[^\x00-\x7f]")


def chars_from_sources() -> set[str]:
    found: set[str] = set()
    for path in (APP_DIR / "src").rglob("*.ts*"):
        if path.suffix not in (".ts", ".tsx") or OUTPUT.resolve() == path.resolve():
            continue
        found.update(NON_ASCII.findall(path.read_text(encoding="utf-8")))
    return found


def chars_from_data() -> set[str]:
    """CJK characters that reach the PDF through clause source references."""
    found: set[str] = set()
    files = list((REPO_ROOT / "data" / "parsed").glob("*/*_latest.json"))
    files += list((REPO_ROOT / "data" / "rules").glob("*/latest.json"))
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        records = payload.get("records") or payload.get("clauses") or []
        for record in records:
            if not isinstance(record, dict):
                continue
            for key in ("Legal_Basis", "source_ref", "Table_Type"):
                value = record.get(key)
                if isinstance(value, str):
                    found.update(NON_ASCII.findall(value))
    return found


def wanted_codepoints() -> set[int]:
    codepoints: set[int] = set()
    for lo, hi in BASE_RANGES:
        codepoints.update(range(lo, hi + 1))
    for ch in EXTRA_CHARS:
        codepoints.add(ord(ch))
    for ch in chars_from_sources() | chars_from_data():
        cp = ord(ch)
        # Emoji need a colour font; variation selectors are not glyphs.
        if cp >= 0x1F000 or 0xFE00 <= cp <= 0xFE0F:
            continue
        codepoints.add(cp)
    return codepoints


def build(source: Path) -> None:
    font = TTFont(str(source))
    if "fvar" in font:
        # The default instance of the variable font is Thin (wght=100).
        # updateFontNames: otherwise the instance keeps the default (Thin) name table and
        # jsPDF writes /BaseFont /NotoSansTC-Thin into every exported PDF
        font = instancer.instantiateVariableFont(font, {"wght": 400}, inplace=True, updateFontNames=True)

    codepoints = wanted_codepoints()
    cmap = font.getBestCmap()
    present = sorted(cp for cp in codepoints if cp in cmap)
    missing = sorted(cp for cp in codepoints if cp not in cmap and cp > 0x7F)

    options = subset.Options()
    options.layout_features = []  # jsPDF ignores GSUB/GPOS
    options.drop_tables += ["GSUB", "GPOS", "GDEF", "BASE", "DSIG", "STAT", "vhea", "vmtx", "VORG", "meta"]
    options.hinting = False
    options.glyph_names = False
    options.notdef_outline = True  # missing characters render as a visible box
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]  # keep copyright and licence
    options.name_legacy = False
    options.recalc_bounds = True
    options.recalc_average_width = True

    subsetter = subset.Subsetter(options=options)
    subsetter.populate(unicodes=present)
    subsetter.subset(font)

    buffer = io.BytesIO()
    font.save(buffer)
    ttf_bytes = buffer.getvalue()
    encoded = base64.b64encode(ttf_bytes).decode("ascii")
    supported = "".join(chr(cp) for cp in present)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "// GENERATED FILE - do not edit by hand. Rebuild with: python3 app/tools/build-pdf-font.py <NotoSansTC[wght].ttf>",
        "//",
        "// Noto Sans TC (Regular), subset to the characters the PDF export needs.",
        "// Copyright 2014-2021 Adobe (http://www.adobe.com/), with Reserved Font Name 'Source'.",
        "// Licensed under the SIL Open Font License, Version 1.1: https://openfontlicense.org",
        "//",
        f"// Glyphs: {font['maxp'].numGlyphs}, characters: {len(present)}, TTF bytes: {len(ttf_bytes)}",
        "",
        "export const NOTO_SANS_TC_FILE = 'NotoSansTC-Subset.ttf'",
        "export const NOTO_SANS_TC_FAMILY = 'NotoSansTC'",
        "",
        "/** Every character that has a glyph in the embedded subset. */",
        "export const NOTO_SANS_TC_CHARS = " + json.dumps(supported, ensure_ascii=False),
        "",
        "/** Base64-encoded TrueType font for jsPDF.addFileToVFS(). */",
        "export const NOTO_SANS_TC_BASE64 =",
    ]
    chunk = 120
    pieces = [encoded[i:i + chunk] for i in range(0, len(encoded), chunk)]
    for index, piece in enumerate(pieces):
        terminator = "" if index == len(pieces) - 1 else " +"
        lines.append(f"  '{piece}'{terminator}")
    lines.append("")
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")

    print(f"wrote {OUTPUT.relative_to(REPO_ROOT)}")
    print(f"  glyphs {font['maxp'].numGlyphs}, characters {len(present)}, ttf {len(ttf_bytes)} bytes, base64 {len(encoded)} bytes")
    if missing:
        print("  characters without a glyph in the source font (will render as a box): "
              + "".join(chr(cp) for cp in missing))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    source = Path(argv[1])
    if not source.is_file():
        print(f"source font not found: {source}")
        return 2
    build(source)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
