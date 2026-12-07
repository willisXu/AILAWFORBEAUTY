"""
JP (Japan) PDF Extractor

從日本化妝品標準PDF中提取數據。

數據來源：
- 化粧品基準 / Standards for Cosmetics (MHW Notification No. 331, 2000)
- MHLW (Ministry of Health, Labour and Welfare)
- 附件2-1: Standards for Cosmetic Products (provisional English translation, 8 pages)

包含：
- Appendix 1: Negative List (配合禁止成分) — a numbered text list
- Appendix 2: Restricted ingredients (配合制限成分) — limits for all cosmetics,
  limits by type / intended purpose of cosmetic, limits by product-type column
- Appendix 3: Preservatives (防腐剤) — limits for all cosmetics + by product type
- Appendix 4: UV absorbers (紫外線吸収剤) — limits for all cosmetics + by product type

All amounts are "g per 100 g" of the cosmetic, i.e. percent by weight.
In the product-type tables a blank cell means "prohibited" for that type and
"○" means "no upper limit" for that type (footnote *1 of the standard).
"""

import re
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from .base_extractor import BasePDFExtractor


APPENDIX_INFO = {
    1: ("prohibited", "Appendix 1 - Negative List", "negative"),
    2: ("restricted", "Appendix 2 - Restricted Ingredients", "restricted"),
    3: ("preservatives", "Appendix 3 - Preservatives", "preservative"),
    4: ("uv_filters", "Appendix 4 - UV Filters", "uv_filter"),
}

TYPE_COLUMNS = [
    "Cosmetics not used for mucosa, rinse-off",
    "Cosmetics not used for mucosa, leave-on",
    "Cosmetics that may be used for mucosa",
]

ALL_COSMETICS = "All cosmetics"
INDENT = 5  # points: ingredient lines are indented relative to scope lines

# Symbol-font private-use glyphs in the translation ('' is the Greek beta)
GLYPH_FIXES = {"": "β", "": "α", "": "γ", "ｇ": "g"}


def _fix_glyphs(text: str) -> str:
    for bad, good in GLYPH_FIXES.items():
        text = text.replace(bad, good)
    return text


class JPExtractor(BasePDFExtractor):
    """日本法規PDF提取器"""

    def __init__(self):
        super().__init__("JP")

    # ------------------------------------------------------------------
    # Amount parsing
    # ------------------------------------------------------------------

    @staticmethod
    def parse_amount(text: str) -> Tuple[Optional[float], str]:
        """
        ('g per 100 g' cell) -> (value in percent or None, description).

        '1.0 g' / '1.0 as total' / '10(*3)' -> number; 'Prohibited' -> prohibited;
        '○' -> no upper limit; '' -> prohibited (product-type tables only, handled
        by the caller); '20000 IU as total' -> no percentage limit.
        """
        cleaned = re.sub(r"\(\*\d+\)", "", text or "").replace("ｇ", "g").strip()
        if not cleaned:
            return None, ""
        if cleaned.lower().startswith("prohibited"):
            return None, "prohibited"
        if cleaned.startswith("○"):
            return None, "no upper limit"
        if re.search(r"\bIU\b", cleaned):
            return None, cleaned
        match = re.match(r"(\d+(?:\.\d+)?)\s*(?:g\b)?(.*)$", cleaned)
        if not match:
            return None, cleaned
        value = float(match.group(1))
        rest = match.group(2).strip(" ,;")
        description = f"{match.group(1)} g/100 g"
        if rest:
            description += f" {rest}"
        return value, description

    # ------------------------------------------------------------------
    # Table parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _cell_lines(page, cell) -> List[Tuple[str, float, float]]:
        """(text, x0, top) for each text line of a table cell."""
        if cell is None:
            return []
        try:
            crop = page.crop(cell)
            lines = crop.extract_text_lines()
        except Exception:
            return []
        return [(_fix_glyphs(ln["text"]).strip(), ln["x0"], ln["top"]) for ln in lines if ln["text"].strip()]

    @staticmethod
    def _is_header_text(text: str) -> bool:
        lowered = text.lower()
        return lowered.startswith("ingredient name") or lowered.startswith("maximum amount")

    @staticmethod
    def _merge_wrapped_amounts(lines: List[Tuple[str, float, float]]) -> List[Tuple[str, float, float]]:
        """A line that does not start a new amount continues the previous one ('0.76 g ( limited ...' + 'amount of ...')."""
        merged: List[Tuple[str, float, float]] = []
        for text, x0, top in lines:
            if merged and not re.match(r"^(\d|Prohibited|○)", text):
                prev_text, prev_x0, prev_top = merged[-1]
                merged[-1] = (f"{prev_text} {text}", prev_x0, prev_top)
            else:
                merged.append((text, x0, top))
        return merged

    def parse_type_table(self, table: List[List[Any]]) -> List[Dict[str, Any]]:
        """4-column table: name + one limit per product-type column."""
        entries = []
        for row in table:
            if len(row) < 4:
                continue
            name = self.join_lines(_fix_glyphs(self.cell_text(row[0])))
            if not name or self._is_header_text(name):
                continue
            values = []
            parts = []
            unlimited = False
            for label, cell in zip(TYPE_COLUMNS, row[1:4]):
                value, description = self.parse_amount(self.cell_text(cell))
                if not description:
                    description = "prohibited"
                if description == "no upper limit":
                    unlimited = True
                if value is not None:
                    values.append(value)
                parts.append(f"{label}: {description}")
            entries.append({
                "name": name,
                "scopes": parts,
                "values": values,
                "unlimited": unlimited,
                "raw": " / ".join(self.cell_text(cell) for cell in row[1:4]),
            })
        return entries

    def parse_simple_table(self, table: List[List[Any]]) -> List[Dict[str, Any]]:
        """2-column table with one ingredient per row (Appendix 3/4 section 1)."""
        entries = []
        for row in table:
            if len(row) < 2:
                continue
            name = self.join_lines(_fix_glyphs(self.cell_text(row[0])))
            amount = self.join_lines(self.cell_text(row[1]))
            if not name or self._is_header_text(name):
                continue
            value, description = self.parse_amount(amount)
            entries.append({
                "name": name,
                "scopes": [f"{ALL_COSMETICS}: {description}"] if description else [],
                "values": [value] if value is not None else [],
                "unlimited": description == "no upper limit",
                "raw": amount,
            })
        return entries

    def scope_table_rows(self, page, table, logical: List[Dict[str, Any]]) -> None:
        """
        Append the rows of an Appendix 2 two-column table to `logical` as
        {scope: [lines], ingredients: [(text, top)], amounts: [(text, top)]}.

        In section 2 the first column holds the type of cosmetic (flush left)
        followed by the indented ingredient names; in section 1 it holds names
        only. A row without any scope line continues the previous logical row,
        also across a page break (hence the shared `logical` list).
        """
        x_left = table.bbox[0]
        rows = []
        for row in table.rows:
            col0 = self._cell_lines(page, row.cells[0]) if row.cells else []
            col1 = self._merge_wrapped_amounts(self._cell_lines(page, row.cells[1])) if len(row.cells) > 1 else []
            if not col0 and not col1:
                continue
            if col0 and self._is_header_text(col0[0][0]):
                continue
            rows.append((col0, col1))

        indented = any(x0 > x_left + INDENT for col0, _ in rows for _, x0, _ in col0)
        for col0, col1 in rows:
            amounts = [(text, top) for text, _, top in col1]
            if not indented:
                # Section 1: every line is a name; wrapped names are grouped by
                # the vertical mid-points between consecutive amount lines.
                amounts.sort(key=lambda item: item[1])
                bounds = [(amounts[i][1] + amounts[i + 1][1]) / 2 for i in range(len(amounts) - 1)]
                groups: List[List[str]] = [[] for _ in range(max(len(amounts), 1))]
                for text, _, top in col0:
                    groups[sum(1 for bound in bounds if top > bound)].append(text)
                ingredients = [(" ".join(group), amounts[i][1] if i < len(amounts) else 0.0)
                               for i, group in enumerate(groups) if group]
                logical.append({"scope": [], "ingredients": ingredients, "amounts": amounts, "section1": True})
                continue

            scope = [text for text, x0, _ in col0 if x0 <= x_left + INDENT]
            ingredients = [(text, top) for text, x0, top in col0 if x0 > x_left + INDENT]
            if scope or not logical or logical[-1]["section1"]:
                logical.append({"scope": scope, "ingredients": ingredients, "amounts": amounts, "section1": False})
            else:
                logical[-1]["ingredients"] += ingredients
                logical[-1]["amounts"] += amounts

    @staticmethod
    def pair_amounts(ingredients: List[Tuple[str, float]], amounts: List[Tuple[str, float]]) -> List[Tuple[str, str]]:
        """Match ingredient lines to amount lines: in order when the counts agree, else by position."""
        if len(ingredients) == len(amounts):
            return [(name, amount) for (name, _), (amount, _) in zip(ingredients, amounts)]
        pairs = []
        for name, top in ingredients:
            best = min(amounts, key=lambda item: abs(item[1] - top), default=None)
            pairs.append((name, best[0] if best and abs(best[1] - top) < 12 else ""))
        return pairs

    # ------------------------------------------------------------------
    # Extraction
    # ------------------------------------------------------------------

    def extract(self) -> Dict[str, Any]:
        """
        提取JP法規數據

        Returns:
            提取的數據字典
        """
        # 查找PDF文件
        pdf_files = self.find_pdf_files("*附件2-1*Standards*.pdf")

        if not pdf_files:
            pdf_files = self.find_pdf_files()

        if not pdf_files:
            print(f"❌ 未找到PDF文件: {self.raw_data_dir}")
            return {}

        pdf_path = pdf_files[0]
        print(f"📄 處理文件: {pdf_path.name}")

        all_data: Dict[str, Any] = {}
        total_count = 0
        try:
            all_data = self.extract_appendices(pdf_path)
            total_count = sum(
                data.get("ingredients_count", 0)
                for data in all_data.values()
                if isinstance(data, dict)
            )
        except Exception as e:
            print(f"❌ 提取失敗: {str(e)}")
            import traceback
            traceback.print_exc()

        # 生成輸出
        output = {
            "jurisdiction": "JP",
            "source": "MHLW - Ministry of Health, Labour and Welfare",
            "source_url": "https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/iyakuhin/keshouhin/",
            "regulation": "化粧品基準 / Standards for Cosmetics",
            "pdf_path": str(pdf_path),
            "metadata": self.create_metadata(
                total_ingredients=total_count,
                source="MHLW - Ministry of Health, Labour and Welfare",
                regulation="化粧品基準 / Standards for Cosmetics",
                published_at="2000-09-29",
                effective_date="2001-04-01"
            ),
            "categories": all_data
        }

        # 保存結果
        self.save_json(output, "extracted_latest.json")

        return output

    def extract_appendices(self, pdf_path: Path) -> Dict[str, Any]:
        import pdfplumber

        entries: Dict[int, List[Dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
        pages_seen: Dict[int, List[int]] = {1: [], 2: [], 3: [], 4: []}
        scope_rows: List[Dict[str, Any]] = []  # Appendix 2 two-column tables, across pages
        current_appendix: Optional[int] = None

        with pdfplumber.open(str(pdf_path)) as pdf:
            for page_num, page in enumerate(pdf.pages):
                lines = page.extract_text_lines()
                markers = []
                for ln in lines:
                    match = re.match(r"^\s*Appendix\s+(\d)\b", ln["text"])
                    if match:
                        markers.append((ln["top"], int(match.group(1))))
                markers.sort()

                # Appendix 1 is a numbered text list, not a table
                if any(n == 1 for _, n in markers) or current_appendix == 1:
                    start = next((top for top, n in markers if n == 1), -1)
                    end = next((top for top, n in markers if n > 1 and top > start), float("inf"))
                    for ln in lines:
                        if not (start < ln["top"] < end):
                            continue
                        match = re.match(r"^\s*(\d{1,3})\.\s+(.+?)\s*$", ln["text"])
                        if match:
                            entries[1].append({"reference_number": match.group(1), "name": match.group(2)})
                    pages_seen[1].append(page_num + 1)

                for table in sorted(page.find_tables(), key=lambda t: t.bbox[1]):
                    appendix = current_appendix
                    for top, n in markers:
                        if top < table.bbox[1]:
                            appendix = n
                    if appendix is None or appendix == 1:
                        continue
                    pages_seen[appendix].append(page_num + 1)
                    grid = table.extract()
                    width = max(len(row) for row in grid) if grid else 0
                    if width >= 4:
                        entries[appendix].extend(self.parse_type_table(grid))
                    elif appendix == 2:
                        self.scope_table_rows(page, table, scope_rows)
                    else:
                        entries[appendix].extend(self.parse_simple_table(grid))

                if markers:
                    current_appendix = markers[-1][1]

        # Appendix 2 two-column tables -> one entry per (scope, ingredient, amount)
        for row in scope_rows:
            scope = " ".join(row["scope"]) if row["scope"] else ALL_COSMETICS
            for name, amount in self.pair_amounts(row["ingredients"], row["amounts"]):
                value, description = self.parse_amount(amount)
                entries[2].append({
                    "name": name,
                    "scopes": [f"{scope}: {description or 'see source'}"],
                    "values": [value] if value is not None else [],
                    "unlimited": description == "no upper limit",
                    "raw": amount,
                })

        result: Dict[str, Any] = {}
        for appendix, (key, label, list_type) in APPENDIX_INFO.items():
            if appendix == 1:
                records = [{
                    "reference_number": entry["reference_number"],
                    "ingredient_name": entry["name"],
                    "cas_no": self.extract_cas_number(entry["name"]),
                    "list_type": list_type,
                } for entry in entries[1]]
            else:
                records = self.merge_entries(entries[appendix], list_type)
            with_limit = sum(1 for record in records if record.get("max_conc_percent") is not None)
            print(f"   ✓ {label}: {len(records)} 條 (最大濃度 {with_limit}; 頁 {sorted(set(pages_seen[appendix]))})")
            result[key] = {
                "name": label,
                "pages": sorted(set(pages_seen[appendix])),
                "ingredients_count": len(records),
                "ingredients": records,
                "extraction_status": "completed" if records else "not_found",
            }
        return result

    def merge_entries(self, entries: List[Dict[str, Any]], list_type: str) -> List[Dict[str, Any]]:
        """
        One record per substance. Max_Conc_Percent is the highest numeric limit
        over the product types / purposes listed for it; it is left empty when
        some type has no upper limit or no numeric limit is given, and the
        per-type limits are kept in `conditions`.
        """
        merged: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for entry in entries:
            display = self.strip_footnote_marker(entry["name"])
            if len(display) < 3:
                continue  # fragment
            key = re.sub(r"\s+", " ", display).lower()
            if key not in merged:
                merged[key] = {"name": display, "scopes": [], "values": [], "unlimited": False, "raw": []}
                order.append(key)
            target = merged[key]
            target["scopes"].extend(entry["scopes"])
            target["values"].extend(entry["values"])
            target["unlimited"] = target["unlimited"] or entry["unlimited"]
            if entry["raw"]:
                target["raw"].append(entry["raw"])

        records = []
        for key in order:
            item = merged[key]
            max_conc = max(item["values"]) if item["values"] and not item["unlimited"] else None
            distinct = sorted(set(item["values"]))
            # Floor = strictest type; between floor and ceiling the verdict depends on the
            # product type. A type in which the substance is prohibited is the strictest
            # case of all, so the floor is zero.
            min_conc = distinct[0] if max_conc is not None and len(distinct) > 1 else None
            if max_conc is not None and max_conc > 0 and any(scope.endswith(": prohibited") for scope in item["scopes"]):
                min_conc = 0.0
            conditions = "; ".join(dict.fromkeys(item["scopes"]))
            record = {
                "ingredient_name": item["name"],
                "cas_no": self.extract_cas_number(item["name"]),
                "max_amount": "; ".join(item["raw"]),
                "max_conc_percent": max_conc,
                "conditions": conditions,
                "list_type": list_type,
            }
            if min_conc is not None:
                record["min_conc_percent"] = min_conc
            records.append(record)
        return records


if __name__ == "__main__":
    extractor = JPExtractor()
    result = extractor.run()
    print(f"\n提取結果摘要:")
    print(f"總記錄數: {result['metadata']['total_ingredients']}")
