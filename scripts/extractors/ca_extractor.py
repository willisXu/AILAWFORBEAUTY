"""
CA (Canada) PDF Extractor

從加拿大Cosmetic Ingredient Hotlist PDF中提取數據。

數據來源：
- Health Canada - Cosmetic Ingredient Hotlist
- 附件4: Cosmetic Ingredient Hotlist

包含：
- Prohibited Ingredients (禁用成分)：Ingredient | CAS | Synonyms and Related Compounds
- Restricted Ingredients (限用成分)：Chemical | CAS | Synonyms | Conditions of Use by
  product type | Maximum Concentration Permitted | Warnings and Cautionary Statements

The restricted table is drawn with decorative rules that make pdfplumber's
default column detection land a few points right of the real cell border (the
first digit of every CAS number then ends up in the ingredient column). The
real borders are the tall thin rectangles of the table grid, so they are passed
to pdfplumber as explicit vertical lines.
"""

import re
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from .base_extractor import BasePDFExtractor


PROHIBITED_COLUMNS = ["ingredient_name", "cas", "synonyms"]
RESTRICTED_COLUMNS = ["ingredient_name", "cas", "synonyms", "conditions_of_use", "max_concentration", "warnings"]
TEXT_FIELDS = ["synonyms", "conditions_of_use", "max_concentration", "warnings"]


class CAExtractor(BasePDFExtractor):
    """加拿大法規PDF提取器"""

    def __init__(self):
        super().__init__("CA")

    # ------------------------------------------------------------------
    # Page / table helpers
    # ------------------------------------------------------------------

    @staticmethod
    def column_borders(page) -> List[float]:
        """x positions of the table grid's vertical borders (tall thin rects)."""
        centres = sorted(set(round((r["x0"] + r["x1"]) / 2, 1)
                             for r in page.rects if r["height"] > 40 and r["width"] < 3))
        borders: List[float] = []
        for x in centres:
            if not borders or x - borders[-1] > 2:
                borders.append(x)
        # The right-hand border is sometimes only drawn as part of the horizontal rules
        rights = [r["x1"] for r in page.rects if r["width"] > 100 and r["height"] < 3]
        if borders and rights and max(rights) - borders[-1] > 20:
            borders.append(round(max(rights), 1))
        return borders

    def page_tables(self, page) -> List[List[List[Any]]]:
        borders = self.column_borders(page)
        if len(borders) >= 3:
            try:
                tables = page.extract_tables({
                    "vertical_strategy": "explicit",
                    "explicit_vertical_lines": borders,
                    "horizontal_strategy": "lines",
                })
                if tables:
                    return tables
            except Exception:  # pragma: no cover - fall back to the default finder
                pass
        return page.extract_tables()

    @staticmethod
    def _norm(text: Any) -> str:
        return re.sub(r"\s+", " ", str(text or "").replace("\n", " ")).strip().lower()

    def classify_table(self, table: List[List[Any]]) -> Optional[str]:
        """'prohibited', 'restricted' or None, from the header rows of the table."""
        header_rows = [row for row in table if self.is_header_row(row)] or table[:3]
        joined = " ".join(self._norm(cell) for row in header_rows for cell in row if cell)
        if "conditions of use" in joined or "maximum concentration" in joined or "ingredient information" in joined:
            return "restricted"
        if "synonyms" in joined and ("ingredient" in joined or "cas" in joined):
            return "prohibited"
        return None

    def is_header_row(self, row: List[Any]) -> bool:
        cells = [self._norm(cell) for cell in row]
        first = cells[0] if cells else ""
        if first in ("ingredient", "chemical", "ingredient information", "ing", "c chemical", "c b chemical") \
                or first.startswith("#"):
            return True
        return any(
            "including but" in cell or "not limited to" in cell or "conditions of use by" in cell
            or cell.startswith("ingredient information") or cell.startswith("redient informat")
            for cell in cells
        )

    @staticmethod
    def is_footnote_row(name: str) -> bool:
        """Table footnotes ('1 Cells in this column are left blank when ...') and the date stamp."""
        if name.lower().startswith("date modified"):
            return True
        return bool(re.match(r"^\d\s+[A-Z][a-z]+\s", name)) and len(name) > 40

    # ------------------------------------------------------------------
    # Records
    # ------------------------------------------------------------------

    def finalise(self, raw: Dict[str, Any], status: str) -> Dict[str, Any]:
        name = self.join_lines(raw.get("ingredient_name", ""))
        cas_numbers = self.extract_all_cas_numbers(raw.get("cas", ""))
        if not cas_numbers:
            cas_numbers = self.extract_all_cas_numbers(name)
        text = {key: self.join_lines(raw.get(key, "")) for key in TEXT_FIELDS}

        record: Dict[str, Any] = {
            "ingredient_name": name,
            "cas_no": cas_numbers[0] if cas_numbers else "",
            "cas_numbers": cas_numbers,
            "synonyms": text["synonyms"],
            "status": status,
        }
        if status == "restricted":
            record["conditions_of_use"] = text["conditions_of_use"]
            record["max_concentration"] = text["max_concentration"]
            # Ceiling and, for multi-case cells ('a) 0.1% b) 3%'), the strictest
            # floor; impurity / trace limits and ranges stay text only
            # (see BasePDFExtractor.limit_fields with strict=True)
            # A lettered case that is 'Not permitted in ...' lowers the floor to zero
            record.update(self.floor_to_zero(
                self.limit_fields(text["max_concentration"], strict=True), text["conditions_of_use"]))
            record["warnings"] = text["warnings"]
            parts = []
            if text["conditions_of_use"]:
                parts.append(f"Conditions of use: {text['conditions_of_use']}")
            if text["max_concentration"]:
                parts.append(f"Maximum concentration permitted: {text['max_concentration']}")
            if text["warnings"]:
                parts.append(f"Warnings: {text['warnings']}")
            record["restriction"] = " | ".join(parts)
        else:
            record["restriction"] = ""
        return record

    @staticmethod
    def dedupe(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
        """Merge rows with the same (name, CAS); later duplicates add any new text."""
        merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
        order: List[Tuple[str, str]] = []
        for record in records:
            key = (re.sub(r"\s+", " ", record["ingredient_name"]).lower(), record.get("cas_no", ""))
            if key not in merged:
                merged[key] = record
                order.append(key)
                continue
            kept = merged[key]
            for field in ("synonyms", "conditions_of_use", "max_concentration", "warnings", "restriction"):
                extra = record.get(field, "")
                if extra and extra not in kept.get(field, ""):
                    kept[field] = f"{kept[field]} | {extra}" if kept.get(field) else extra
            if kept.get("max_conc_percent") is None and record.get("max_conc_percent") is not None:
                kept["max_conc_percent"] = record["max_conc_percent"]
                if record.get("min_conc_percent") is not None:
                    kept["min_conc_percent"] = record["min_conc_percent"]
            for cas in record.get("cas_numbers", []):
                if cas not in kept["cas_numbers"]:
                    kept["cas_numbers"].append(cas)
        return [merged[key] for key in order], len(records) - len(order)

    def extract(self) -> Dict[str, Any]:
        """
        提取CA法規數據

        Returns:
            提取的數據字典
        """
        # 查找PDF文件
        pdf_files = self.find_pdf_files("*附件4*Hotlist*.pdf")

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
            all_data = self.extract_tables(pdf_path)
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
            "jurisdiction": "CA",
            "source": "Health Canada - Cosmetic Ingredient Hotlist",
            "source_url": "https://www.canada.ca/en/health-canada/services/consumer-product-safety/cosmetics/cosmetic-ingredient-hotlist-prohibited-restricted-ingredients.html",
            "regulation": "Cosmetic Ingredient Hotlist",
            "pdf_path": str(pdf_path),
            "metadata": self.create_metadata(
                total_ingredients=total_count,
                source="Health Canada - Cosmetic Ingredient Hotlist",
                regulation="Cosmetic Ingredient Hotlist",
                published_at="2025-02",
                effective_date="2025-02-28"
            ),
            "categories": all_data
        }

        # 保存結果
        self.save_json(output, "extracted_latest.json")

        return output

    def extract_tables(self, pdf_path: Path) -> Dict[str, Any]:
        """Sweep every page; each table is classified by its own header row."""
        import pdfplumber

        raw: Dict[str, List[Dict[str, Any]]] = {"prohibited": [], "restricted": []}
        first_page: Dict[str, int] = {}
        header_rows = 0
        continuation_rows = 0
        skipped_rows = 0

        with pdfplumber.open(str(pdf_path)) as pdf:
            for page_num, page in enumerate(pdf.pages):
                for table in self.page_tables(page):
                    if not table or len(table) < 2:
                        continue
                    section = self.classify_table(table)
                    if section is None:
                        continue
                    first_page.setdefault(section, page_num + 1)
                    columns = RESTRICTED_COLUMNS if section == "restricted" else PROHIBITED_COLUMNS
                    records = raw[section]

                    header_idx = [idx for idx, row in enumerate(table) if self.is_header_row(row)]
                    first_data = header_idx[-1] + 1 if header_idx else 0
                    header_rows += first_data
                    for row in table[first_data:]:
                        if self.is_header_row(row):
                            header_rows += 1
                            continue
                        cells = {columns[i]: self.cell_text(row[i]) for i in range(min(len(row), len(columns)))}
                        cells = {key: value for key, value in cells.items() if value}
                        if not cells:
                            continue

                        name = self.join_lines(cells.get("ingredient_name", ""))
                        if self.is_footnote_row(name):
                            skipped_rows += 1
                            continue

                        if name:
                            records.append(dict(cells))
                            continue

                        # Continuation of the previous entry (page break or sub-case a)/b)/c))
                        if records:
                            continuation_rows += 1
                            previous = records[-1]
                            for key, value in cells.items():
                                previous[key] = (previous[key] + "\n" + value) if previous.get(key) else value

                if page_num % 20 == 0:
                    print(f"   已掃描到第 {page_num + 1} 頁，禁用 {len(raw['prohibited'])} / 限用 {len(raw['restricted'])} 條...")

        result: Dict[str, Any] = {}
        for section, label in (("prohibited", "Prohibited Ingredients"), ("restricted", "Restricted Ingredients")):
            records = [self.finalise(record, section) for record in raw[section]]
            records, merged = self.dedupe(records)
            with_cas = sum(1 for record in records if record["cas_no"])
            with_limit = sum(1 for record in records if record.get("max_conc_percent") is not None)
            print(f"   ✓ {label}: {len(records)} 條 (CAS {with_cas}, 最大濃度 {with_limit}, 合併重複 {merged})")
            result[section] = {
                "name": label,
                "start_page": first_page.get(section),
                "ingredients_count": len(records),
                "ingredients": records,
                "extraction_status": "completed" if records else "not_found",
                "duplicates_merged": merged,
            }

        print(f"   表頭列 {header_rows}、續行 {continuation_rows}、註腳列 {skipped_rows} 已處理")
        return result


if __name__ == "__main__":
    extractor = CAExtractor()
    result = extractor.run()
    print(f"\n提取結果摘要:")
    print(f"總記錄數: {result['metadata']['total_ingredients']}")
