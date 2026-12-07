"""
Base PDF Extractor

PDF表格提取器基類，提供通用的PDF解析功能。
"""

import re
import json
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from abc import ABC, abstractmethod
from datetime import datetime

try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
except ImportError:
    PDFPLUMBER_AVAILABLE = False

try:
    from PyPDF2 import PdfReader
    PYPDF2_AVAILABLE = True
except ImportError:
    PYPDF2_AVAILABLE = False


def _is_cjk(char: str) -> bool:
    """True for CJK ideographs, kana and CJK/fullwidth punctuation (no space when joining lines)."""
    code = ord(char)
    return (0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0x3000 <= code <= 0x30FF
            or 0xFF00 <= code <= 0xFFEF)


class BasePDFExtractor(ABC):
    """PDF提取器基類"""

    def __init__(self, jurisdiction: str):
        """
        初始化提取器

        Args:
            jurisdiction: 轄區代碼 (EU, ASEAN, JP, CN, CA)
        """
        self.jurisdiction = jurisdiction
        self.raw_data_dir = Path("data/raw") / jurisdiction
        self.output_dir = Path("data/extracted") / jurisdiction
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def find_pdf_files(self, pattern: str = "*.pdf") -> List[Path]:
        """
        查找PDF文件

        Args:
            pattern: 文件名模式

        Returns:
            PDF文件路徑列表
        """
        pdf_files = []

        # 在主目錄查找
        pdf_files.extend(self.raw_data_dir.glob(pattern))

        # 在pdfs子目錄查找
        pdfs_dir = self.raw_data_dir / "pdfs"
        if pdfs_dir.exists():
            pdf_files.extend(pdfs_dir.glob(pattern))

        return sorted(pdf_files)

    def extract_text_pypdf2(self, pdf_path: Path, start_page: int = 0,
                           end_page: Optional[int] = None) -> List[str]:
        """
        使用PyPDF2提取文本

        Args:
            pdf_path: PDF文件路徑
            start_page: 起始頁碼（0-based）
            end_page: 結束頁碼（不含），None表示到最後

        Returns:
            每頁的文本列表
        """
        if not PYPDF2_AVAILABLE:
            raise ImportError("PyPDF2 not installed. Run: pip install PyPDF2")

        reader = PdfReader(str(pdf_path))
        total_pages = len(reader.pages)

        if end_page is None:
            end_page = total_pages
        else:
            end_page = min(end_page, total_pages)

        texts = []
        for i in range(start_page, end_page):
            page = reader.pages[i]
            text = page.extract_text()
            texts.append(text)

        return texts

    def extract_tables_pdfplumber(self, pdf_path: Path, start_page: int = 0,
                                  end_page: Optional[int] = None) -> List[List[List[str]]]:
        """
        使用pdfplumber提取表格

        Args:
            pdf_path: PDF文件路徑
            start_page: 起始頁碼（0-based）
            end_page: 結束頁碼（不含），None表示到最後

        Returns:
            每頁的表格列表（每個表格是二維字符串列表）
        """
        if not PDFPLUMBER_AVAILABLE:
            raise ImportError("pdfplumber not installed. Run: pip install pdfplumber")

        all_tables = []

        with pdfplumber.open(str(pdf_path)) as pdf:
            total_pages = len(pdf.pages)

            if end_page is None:
                end_page = total_pages
            else:
                end_page = min(end_page, total_pages)

            for i in range(start_page, end_page):
                page = pdf.pages[i]
                tables = page.extract_tables()
                all_tables.append(tables if tables else [])

        return all_tables

    def find_table_start(self, texts: List[str], keywords: List[str]) -> Optional[int]:
        """
        查找表格開始頁碼

        Args:
            texts: 頁面文本列表
            keywords: 關鍵詞列表（任一匹配即可）

        Returns:
            頁碼（0-based），找不到返回None
        """
        for i, text in enumerate(texts):
            if any(keyword in text for keyword in keywords):
                return i
        return None

    def clean_text(self, text: str) -> str:
        """
        清理文本

        Args:
            text: 原始文本

        Returns:
            清理後的文本
        """
        if not text:
            return ""

        # 移除多餘空白
        text = re.sub(r'\s+', ' ', text)
        text = text.strip()

        return text

    def extract_cas_number(self, text: str) -> Optional[str]:
        """
        從文本中提取CAS號

        Args:
            text: 文本

        Returns:
            CAS號，找不到返回None
        """
        if not text:
            return None

        # CAS號格式: XXXXXX-XX-X 或 XXXXX-XX-X 或 XXXX-XX-X
        pattern = r'\b\d{2,7}-\d{2}-\d\b'
        match = re.search(pattern, text)

        return match.group(0) if match else None

    # ------------------------------------------------------------------
    # Shared cell / text helpers (additive; used by the per-jurisdiction
    # extractors for multi-column regulatory tables)
    # ------------------------------------------------------------------

    @staticmethod
    def cell_text(cell: Any) -> str:
        """Raw cell text with line breaks preserved ('' for None)."""
        if cell is None:
            return ""
        return str(cell).replace("\r", "").strip()

    # pdfplumber table settings that keep the information join_lines(wrap_hints=True)
    # relies on: the space glyph a word processor prints at the end of a line that
    # wraps between words (a line without one wrapped inside a word), and a vertical
    # tolerance wide enough to put sub/superscript digits back on their baseline.
    TEXT_SETTINGS_WRAP_HINTS = {"text_keep_blank_chars": True}
    TEXT_SETTINGS_SUBSCRIPTS = {"text_keep_blank_chars": True, "text_y_tolerance": 5}

    # Words that start a line after an ordinary between-word wrap; never the
    # continuation of a broken chemical name.
    WRAP_STOPWORDS = frozenset("""
        a an and or if its their except with of in the for as by to from when used not on at
        is are be may must which that this than including only other also all any but into
        under over per no salts salt acid acids ester esters derivatives product products
        extract extracts oil oils containing content contain contains compounds mixture
    """.split())

    @classmethod
    def is_mid_word_wrap(cls, previous: str, line: str) -> bool:
        """
        True when `line` continues the last word of `previous` (the layout
        engine broke a word that was wider than the column).

        Only called for a line break without a trailing space glyph. Justified
        paragraphs drop that glyph too, so the fragments must also read as one
        chemical token: the head carries a digit or bracket and ends in a letter,
        the tail starts with a lower-case letter that is not an ordinary word
        ('3-aminopyri' + 'dine HCl', 'bis(8-hydroxyquinoli' + 'nium) sulfate');
        or an all-caps glossary name broken before a 1-2 letter fragment closed
        by a slash ('BUTYLPARABEN/PROPYLPARABE' + 'N/SODIUM'). The joined token
        must be long: short words are never broken.
        """
        head = previous.rsplit(None, 1)[-1] if previous.strip() else ""
        tail = line.split(None, 1)[0] if line.strip() else ""
        if not head or not tail or len(head) + len(tail) < 10:
            return False
        if re.search(r"[A-Za-z]$", head) and re.search(r"[0-9()\[\]]", head) and re.match(r"[a-z]", tail):
            word = re.match(r"[a-z]+", tail).group(0)
            return word not in cls.WRAP_STOPWORDS
        if re.search(r"[A-Z]$", head) and re.match(r"[A-Z]{1,2}/", tail):
            return True
        return False

    @classmethod
    def join_lines(cls, text: str, join_fragments: bool = False, wrap_hints: bool = False) -> str:
        """
        Join the wrapped lines of a table cell into one line.

        A line that ends with a hyphen or slash (a chemical name broken at a
        hyphen, 'A /' + 'B') or a CJK boundary is joined without a space;
        otherwise a space is inserted. With join_fragments (for name cells) a
        line that is only a 1-3 letter lower-case fragment ('dioxan' + 'e',
        'di' + 'ol') is also joined without a space. Whitespace is collapsed.

        With wrap_hints the cell text must come from pdfplumber with
        text_keep_blank_chars=True (TEXT_SETTINGS_WRAP_HINTS): a line that wraps
        between words then ends with the space glyph the document printed there,
        so a line *without* a trailing space followed by a word fragment (see
        is_mid_word_wrap) is a word broken by the layout engine and is re-joined
        without a space ('bis(8-hydroxyquinoli' + 'nium) sulfate').
        """
        if not text:
            return ""
        raw_lines = [ln for ln in str(text).split("\n") if ln.strip()]
        out = ""
        word_boundary = True
        for raw in raw_lines:
            ln = raw.strip()
            if not out:
                out = ln
            elif out.endswith(("-", "/")) or ln.startswith("/") or _is_cjk(out[-1]) or _is_cjk(ln[0]):
                out += ln
            elif join_fragments and re.fullmatch(r"[a-z]{1,3}", ln) and out[-1].isalpha():
                out += ln
            elif wrap_hints and not word_boundary and cls.is_mid_word_wrap(out, ln):
                out += ln
            else:
                out += " " + ln
            word_boundary = raw != raw.rstrip()
        return re.sub(r"\s+", " ", out).strip()

    @staticmethod
    def merge_subscript_lines(text: str) -> str:
        """
        Re-attach subscript digits that pdfplumber emits as a separate line.

        'Alkyl(C -C )\\n12 22\\ntrimethyl' -> 'Alkyl(C12-C22)\\ntrimethyl'.
        A digits-only line is merged into the preceding line when that line has
        exactly as many placeholders (an upper-case element symbol followed by a
        lone space before a non-alphanumeric character or the end of the line)
        as there are numbers, or when a single number follows a line ending in
        an upper-case letter ('NaO' + '2'); otherwise the text is left untouched.
        """
        if not text or "\n" not in text:
            return text or ""
        lines = str(text).split("\n")
        result: List[str] = []
        for line in lines:
            stripped = line.strip()
            if result and stripped and re.fullmatch(r"\d+(?:-\d+)?(?:\s+\d+(?:-\d+)?)*", stripped):
                numbers = stripped.split()
                target = result[-1]
                # a subscript follows an element symbol: 'C -C )', 'D 和D', 'SO ,'
                placeholders = [m.start() for m in re.finditer(r"(?<=[A-Z]) (?=[^A-Za-z0-9]|$)", target)]
                if len(placeholders) == len(numbers):
                    rebuilt = target
                    for pos, num in sorted(zip(placeholders, numbers), reverse=True):
                        following = rebuilt[pos + 1:pos + 2]
                        rebuilt = rebuilt[:pos] + num + (" " if following == "(" else "") + rebuilt[pos + 1:]
                    result[-1] = rebuilt
                    continue
                if not placeholders and len(numbers) == 1 and target.rstrip()[-1:].isupper():
                    # Subscript at the end of the line: 'NaO' + '2' -> 'NaO2'
                    result[-1] = target.rstrip() + numbers[0]
                    continue
            result.append(line)
        return "\n".join(result)

    @staticmethod
    def strip_footnote_marker(text: str) -> str:
        """Remove a trailing footnote marker such as '(1)' or '(*3)' from a name."""
        if not text:
            return ""
        return re.sub(r"\s*\(\*?\d{1,2}\)\s*$", "", text).strip()

    def extract_all_cas_numbers(self, text: str) -> List[str]:
        """All CAS numbers in the text, in order, without duplicates."""
        if not text:
            return []
        joined = self.join_lines(str(text))
        seen: List[str] = []
        for match in re.finditer(r"\b\d{2,7}-\d{2}-\d\b", joined):
            if match.group(0) not in seen:
                seen.append(match.group(0))
        return seen

    @staticmethod
    def extract_percentages(text: str) -> List[float]:
        """All percentage values in the text ('0,5 %' -> 0.5), in order."""
        if not text:
            return []
        values: List[float] = []
        for match in re.finditer(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*%", str(text)):
            try:
                values.append(float(match.group(1).replace(",", ".")))
            except ValueError:
                continue
        return values

    def first_percentage(self, text: str) -> Optional[float]:
        """The first percentage in the text, or None."""
        values = self.extract_percentages(text)
        return values[0] if values else None

    def single_percentage(self, text: str) -> Optional[float]:
        """
        The percentage in the text when it carries exactly one unambiguous
        limit; None when there is no percentage, several different values, a
        range ('between 3% and 18%') or an impurity/trace limit.
        """
        if not text:
            return None
        lowered = str(text).lower()
        if any(word in lowered for word in ("between", "impurit", "w/w of", "µg", "ug/g", "ppm", "trace")):
            return None
        if re.search(r"%\s*(?:w/w\s*)?of\s", lowered):  # '0.5% of 2-methoxypropanol': a limit on a contaminant
            return None
        values = sorted(set(self.extract_percentages(text)))
        return values[0] if len(values) == 1 else None

    IMPURITY_WORDS = ("between", "impurit", "w/w of", "µg", "ug/g", "ppm", "trace")

    def percentage_bounds(self, text: str, strict: bool = False) -> "Optional[Tuple[float, float]]":
        """
        (lowest, highest) distinct percentage in a limit cell, or None when it
        carries no percentage. With strict=True (Hotlist-style cells) impurity /
        trace limits and 'between' ranges yield None as well.
        """
        if not text:
            return None
        if strict:
            lowered = str(text).lower()
            if any(word in lowered for word in self.IMPURITY_WORDS):
                return None
            if re.search(r"%\s*(?:w/w\s*)?of\s", lowered):
                return None
        values = sorted(set(self.extract_percentages(text)))
        if not values:
            return None
        return values[0], values[-1]

    def limit_fields(self, text: str, strict: bool = False) -> "Dict[str, Optional[float]]":
        """
        Numeric limit fields for a record, from the maximum-concentration text.

        max_conc_percent is the ceiling: no listed product type allows more, so a
        concentration above it is non-compliant everywhere. When the cell lists
        several cases (rinse-off / leave-on / oral ...), min_conc_percent carries
        the strictest value; between the two the verdict depends on the product
        type and the checker asks for manual verification instead of passing.
        """
        bounds = self.percentage_bounds(text, strict=strict)
        if bounds is None:
            return {"max_conc_percent": None}
        lowest, highest = bounds
        fields: "Dict[str, Optional[float]]" = {"max_conc_percent": highest}
        if lowest < highest:
            fields["min_conc_percent"] = lowest
        return fields

    def save_json(self, data: Dict[str, Any], filename: str):
        """
        保存JSON文件

        Args:
            data: 數據字典
            filename: 文件名
        """
        output_path = self.output_dir / filename

        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        print(f"✓ 已保存: {output_path}")

    def create_metadata(self, total_ingredients: int, **kwargs) -> Dict[str, Any]:
        """
        創建元數據

        Args:
            total_ingredients: 成分總數
            **kwargs: 其他元數據字段

        Returns:
            元數據字典
        """
        metadata = {
            "jurisdiction": self.jurisdiction,
            "extracted_at": datetime.utcnow().isoformat() + "Z",
            "total_ingredients": total_ingredients,
            "extractor": "pdf_table_extractor",
            "extractor_version": "1.0.0",
        }

        metadata.update(kwargs)
        return metadata

    @abstractmethod
    def extract(self) -> Dict[str, Any]:
        """
        提取數據（子類必須實現）

        Returns:
            提取的數據字典
        """
        pass

    def run(self) -> Dict[str, Any]:
        """
        運行提取器

        Returns:
            提取結果
        """
        print(f"\n{'='*80}")
        print(f"開始提取 {self.jurisdiction} 法規PDF數據")
        print(f"{'='*80}\n")

        result = self.extract()

        print(f"\n{'='*80}")
        print(f"{self.jurisdiction} 數據提取完成")
        print(f"{'='*80}\n")

        return result
