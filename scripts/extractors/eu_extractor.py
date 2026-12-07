"""
EU (European Union) PDF Extractor

從歐盟化妝品法規PDF中提取數據。

數據來源：
- Regulation (EC) No 1223/2009
- 5個Annex PDF文件：
  * 附件1-1: LIST OF SUBSTANCES PROHIBITED (Annex II)
  * 附件1-2: LIST OF SUBSTANCES RESTRICTED (Annex III)
  * 附件1-3: LIST OF COLORANTS ALLOWED (Annex IV)
  * 附件1-4: LIST OF PRESERVATIVES ALLOWED (Annex V)
  * 附件1-5: LIST OF UV FILTERS ALLOWED (Annex VI)

表格結構 (CosIng 匯出)：
  Annex II   : Ref | Chemical name/INN | CAS | EC | Update date
  Annex III/V/VI : Ref | Chemical name/INN | INCI glossary name | CAS | EC |
                   [restriction block: product type, maximum concentration, other,
                    wording of conditions/warnings] | Update date
  Annex IV   : Ref | Chemical name | Colour Index / INCI | CAS | EC | Colour |
               [restriction block] | Update date

The identification columns are mapped from the header rows. The restriction
block is resolved from the data itself: in the CosIng PDF export the block
cells are not aligned with the header labels (the product-type text is missing
in Annexes III/V/VI and an empty column precedes it in Annex IV), so the column
with the highest share of percentage cells is taken as the maximum
concentration, columns before it as product type and the columns after it as
"other" and "wording of conditions of use and warnings".
"""

from pathlib import Path
from typing import Dict, List, Any, Optional
from .base_extractor import BasePDFExtractor


# Header label fragments (lower-cased) -> identification column roles.
HEADER_ROLES = [
    ("reference", "reference_number"),
    ("chemical name", "chemical_name"),
    ("common ingredients", "inci_name"),
    ("colour index", "inci_name"),
    ("cas", "cas"),
    ("ec number", "ec_number"),
    ("update", "update_date"),
    ("color", "color"),
    ("colour", "color"),
]

ID_ROLES = {"reference_number", "chemical_name", "inci_name", "cas", "ec_number", "color", "update_date"}

# Positional fallback when a table carries no recognisable header row
# (identification columns only; the restriction block is resolved from data).
ANNEX_ID_COLUMNS = {
    5: {0: "reference_number", 1: "chemical_name", 2: "cas", 3: "ec_number", 4: "update_date"},
    10: {0: "reference_number", 1: "chemical_name", 2: "inci_name", 3: "cas", 4: "ec_number", 9: "update_date"},
    11: {0: "reference_number", 1: "chemical_name", 2: "inci_name", 3: "cas", 4: "ec_number", 5: "color",
         10: "update_date"},
}

BLOCK_ROLES_AFTER_MAX = ["other", "wording"]


class EUExtractor(BasePDFExtractor):
    """歐盟法規PDF提取器"""

    def __init__(self):
        super().__init__("EU")

        # PDF文件映射
        self.pdf_mappings = {
            "prohibited": {
                "name": "Annex II - Prohibited Substances",
                "filename_pattern": "*附件1-1*PROHIBITED*.pdf",
                "keywords": ["Annex II", "PROHIBITED", "Reference number", "Chemical name"],
            },
            "restricted": {
                "name": "Annex III - Restricted Substances",
                "filename_pattern": "*附件1-2*.pdf",
                "keywords": ["Annex III", "RESTRICTED", "Reference number", "Chemical name"],
            },
            "colorants": {
                "name": "Annex IV - Colorants",
                "filename_pattern": "*附件1-3*COLORANTS*.pdf",
                "keywords": ["Annex IV", "COLORANTS", "Colour Index", "Chemical name"],
            },
            "preservatives": {
                "name": "Annex V - Preservatives",
                "filename_pattern": "*附件1-4*PRESERVATIVES*.pdf",
                "keywords": ["Annex V", "PRESERVATIVES", "Reference number", "Chemical name"],
            },
            "uv_filters": {
                "name": "Annex VI - UV Filters",
                "filename_pattern": "*附件1-5*UV*.pdf",
                "keywords": ["Annex VI", "UV", "Reference number", "Chemical name"],
            }
        }

    def extract(self) -> Dict[str, Any]:
        """
        提取EU法規數據

        Returns:
            提取的數據字典
        """
        print(f"📁 掃描PDF文件...")

        all_data = {}
        total_count = 0

        for table_type, config in self.pdf_mappings.items():
            print(f"\n處理 {config['name']}...")

            # 查找對應的PDF
            pdf_files = list(self.raw_data_dir.glob(config["filename_pattern"]))

            if not pdf_files:
                print(f"   ⚠️  未找到文件: {config['filename_pattern']}")
                all_data[table_type] = {
                    "name": config["name"],
                    "status": "file_not_found",
                    "ingredients_count": 0,
                    "ingredients": []
                }
                continue

            pdf_path = pdf_files[0]
            print(f"   📄 {pdf_path.name}")

            # 提取表格數據
            data = self.extract_annex_table(pdf_path, config, table_type)
            all_data[table_type] = data
            total_count += data.get("ingredients_count", 0)

        # 生成輸出
        output = {
            "jurisdiction": "EU",
            "source": "European Commission - CosIng Database",
            "source_url": "https://ec.europa.eu/growth/tools-databases/cosing/",
            "regulation": "Regulation (EC) No 1223/2009",
            "metadata": self.create_metadata(
                total_ingredients=total_count,
                source="European Commission - CosIng Database",
                regulation="Regulation (EC) No 1223/2009",
                published_at="2024-04-04",
                effective_date="2024-04-24"
            ),
            "annexes": all_data
        }

        # 保存結果
        self.save_json(output, "extracted_latest.json")

        return output

    # ------------------------------------------------------------------
    # Table structure helpers
    # ------------------------------------------------------------------

    @staticmethod
    def is_header_row(row: List[Any]) -> bool:
        """True for the two header rows that CosIng repeats on every page."""
        first = str(row[0] or "").replace("\n", " ").strip().lower()
        second = str(row[1] or "").replace("\n", " ").strip().lower() if len(row) > 1 else ""
        if first.startswith("reference") or "substance identification" in second:
            return True
        return second.startswith("chemical name")

    def detect_id_columns(self, header_rows: List[List[Any]], width: int) -> Optional[Dict[int, str]]:
        """
        Map column index -> identification role from the header rows.

        The CosIng annexes use a two-row header: group labels on the first row
        ('Substance identification', 'Restrictions', ...), column labels on the
        second. Only identification columns are taken from the header; the
        restriction block is resolved from the data (see resolve_block_roles).
        """
        if not header_rows:
            return None
        roles: Dict[int, str] = {}
        for col in range(width):
            labels = []
            for row in reversed(header_rows):  # most specific label first
                label = str(row[col] or "").replace("\n", " ").strip().lower() if col < len(row) else ""
                if label and label not in ("substance identification", "restrictions", "conditions"):
                    labels.append(label)
            for label in labels:
                role = next((role for fragment, role in HEADER_ROLES if fragment in label), None)
                if role:
                    roles[col] = role
                    break
        if list(roles.values()).count("reference_number") != 1 or "chemical_name" not in roles.values():
            return None
        return roles

    @staticmethod
    def resolve_block_roles(records: List[Dict[str, Any]], id_roles: Dict[int, str], width: int) -> Dict[int, str]:
        """
        Assign roles to the restriction-block columns from the data.

        The block is every column that is not an identification column. The
        column with the highest share of percentage cells (and at least one) is
        the maximum concentration; non-empty columns before it hold the product
        type, the non-empty columns after it 'other' and the 'wording of
        conditions of use and warnings'. Columns that are empty across the whole
        annex are ignored.
        """
        block = [col for col in range(width) if col not in id_roles]
        nonempty = {col: 0 for col in block}
        percent = {col: 0 for col in block}
        for record in records:
            for col in block:
                text = record["cells"].get(col, "")
                if text:
                    nonempty[col] += 1
                    if "%" in text:
                        percent[col] += 1

        populated = [col for col in block if nonempty[col] > 0]
        roles: Dict[int, str] = {}
        if not populated:
            return roles

        with_percent = [col for col in populated if percent[col] > 0]
        if with_percent:
            max_col = max(with_percent, key=lambda col: (percent[col] / nonempty[col], percent[col]))
            roles[max_col] = "max_concentration"
            before = [col for col in populated if col < max_col]
            after = [col for col in populated if col > max_col]
            for col in before:
                roles[col] = "product_type"
            for col, role in zip(after, BLOCK_ROLES_AFTER_MAX):
                roles[col] = role
        else:
            # No limits at all: treat the populated columns as other/wording
            for col, role in zip(populated, ["product_type"] + BLOCK_ROLES_AFTER_MAX):
                roles[col] = role
        return roles

    def _conditions_text(self, record: Dict[str, str]) -> str:
        """Human readable restriction text, built from the restriction columns."""
        parts = []
        if record.get("color"):
            parts.append(f"Colour: {record['color']}")
        if record.get("product_type"):
            parts.append(f"Product type/body parts: {record['product_type']}")
        if record.get("max_concentration"):
            parts.append(f"Maximum concentration: {record['max_concentration']}")
        if record.get("other"):
            parts.append(f"Other: {record['other']}")
        if record.get("wording"):
            parts.append(f"Conditions of use/warnings: {record['wording']}")
        if not parts and record.get("ec_number", "").strip("- "):
            # Nothing better (Annex II): keep the EC number as the only identifier
            parts.append(f"EC No. {record['ec_number']}")
        return " | ".join(parts)

    def finalise_record(self, record: Dict[str, Any], roles: Dict[int, str], annex_name: str) -> Dict[str, Any]:
        """Collapse the raw multi-line cells into the output fields."""
        fields: Dict[str, str] = {}
        for col, role in roles.items():
            text = record["cells"].get(col, "")
            if not text:
                continue
            fields[role] = (fields[role] + "\n" + text) if role in fields else text
        # wrap_hints: the cells keep their trailing space glyphs (TEXT_SETTINGS_WRAP_HINTS),
        # so 'BUTYLPARABEN/PROPYLPARABE' + 'N/SODIUM' is re-joined as one word
        joined = {role: self.join_lines(text, wrap_hints=True) for role, text in fields.items()}

        chemical_name = joined.get("chemical_name", "")
        inci_name = joined.get("inci_name", "")

        cas_numbers = self.extract_all_cas_numbers(fields.get("cas", ""))
        if not cas_numbers:
            cas_numbers = self.extract_all_cas_numbers(chemical_name)

        max_conc_text = joined.get("max_concentration", "")
        out = {
            "reference_number": joined.get("reference_number", ""),
            "chemical_name": chemical_name,
            "inci_name": inci_name or chemical_name,
            "cas_no": cas_numbers[0] if cas_numbers else None,
            "cas_numbers": cas_numbers,
            "ec_number": joined.get("ec_number", ""),
            "product_type": joined.get("product_type", ""),
            "max_concentration": max_conc_text,
            # Ceiling (and floor when the cell lists several product types),
            # see BasePDFExtractor.limit_fields
            **self.limit_fields(max_conc_text),
            "other_restrictions": joined.get("other", ""),
            "warnings": joined.get("wording", ""),
            "update_date": joined.get("update_date", ""),
            "annex": annex_name,
        }
        if "color" in joined:
            out["color"] = joined["color"]
        # Keys read by scripts/convert_extracted_to_parsed.py
        out["restrictions"] = joined.get("product_type", "") or max_conc_text
        out["conditions"] = self._conditions_text(joined)
        return out

    def extract_annex_table(self, pdf_path: Path, config: Dict, table_type: str = "") -> Dict[str, Any]:
        """
        提取單個Annex表格

        Args:
            pdf_path: PDF文件路徑
            config: 表格配置
            table_type: prohibited / restricted / colorants / preservatives / uv_filters

        Returns:
            提取的數據
        """
        try:
            # 使用PyPDF2提取文本
            texts = self.extract_text_pypdf2(pdf_path)

            # 查找表格開始
            start_page = self.find_table_start(texts, config["keywords"])

            if start_page is None:
                print(f"   ⚠️  未找到表格開始標記")
                return {
                    "name": config["name"],
                    "pdf_file": pdf_path.name,
                    "ingredients_count": 0,
                    "ingredients": [],
                    "extraction_status": "pending",
                    "note": "需要在本地環境或CI中使用pdfplumber提取完整表格數據"
                }

            print(f"   ✓ 表格開始於第 {start_page + 1} 頁")

            # 使用pdfplumber提取表格數據
            try:
                import pdfplumber

                raw_records: List[Dict[str, Any]] = []
                id_roles: Optional[Dict[int, str]] = None
                width: Optional[int] = None
                skipped_deleted = 0
                continuation_rows = 0

                with pdfplumber.open(str(pdf_path)) as pdf:
                    # 從找到的起始頁開始掃描
                    for page_num in range(start_page, len(pdf.pages)):
                        page = pdf.pages[page_num]
                        tables = page.extract_tables(self.TEXT_SETTINGS_WRAP_HINTS)

                        for table in tables:
                            if not table or len(table) < 2:
                                continue

                            table_width = max(len(row) for row in table)
                            header_rows = [row for row in table if self.is_header_row(row)]
                            detected = self.detect_id_columns(header_rows, table_width)
                            if detected:
                                if width is not None and table_width != width:
                                    continue  # a differently shaped table is not this annex
                                id_roles, width = detected, table_width
                            elif id_roles is None or table_width != width:
                                fallback = ANNEX_ID_COLUMNS.get(table_width)
                                if not fallback or (width is not None and table_width != width):
                                    continue  # not an annex table (e.g. a legend)
                                id_roles, width = dict(fallback), table_width

                            ref_col = next(col for col, role in id_roles.items() if role == "reference_number")
                            name_col = next(col for col, role in id_roles.items() if role == "chemical_name")

                            for row in table:
                                if self.is_header_row(row):
                                    continue

                                cells = {col: self.cell_text(row[col]) for col in range(min(len(row), width))}
                                cells = {col: text for col, text in cells.items() if text}
                                if not cells:
                                    continue

                                ref_number = self.join_lines(cells.get(ref_col, ""))
                                chemical_name = self.join_lines(cells.get(name_col, ""))

                                if chemical_name.lower().startswith("moved or deleted"):
                                    skipped_deleted += 1
                                    continue

                                if ref_number and chemical_name:
                                    raw_records.append({"cells": cells})
                                    continue

                                # No reference number: the entry continues from the
                                # previous row (page break or sub-item a)/b)/c)).
                                if raw_records and not ref_number:
                                    continuation_rows += 1
                                    previous = raw_records[-1]["cells"]
                                    for col, text in cells.items():
                                        if id_roles.get(col) in ("reference_number", "update_date"):
                                            continue
                                        previous[col] = (previous[col] + "\n" + text) if previous.get(col) else text

                        # 進度顯示
                        if (page_num - start_page) % 10 == 0:
                            print(f"   已掃描到第 {page_num + 1} 頁，找到 {len(raw_records)} 條記錄...")

                if not raw_records or id_roles is None or width is None:
                    print("   ⚠️  未找到任何表格資料列")
                    return {
                        "name": config["name"],
                        "pdf_file": pdf_path.name,
                        "pdf_path": str(pdf_path),
                        "table_start_page": start_page + 1,
                        "ingredients_count": 0,
                        "ingredients": [],
                        "extraction_status": "no_rows",
                    }

                roles = dict(id_roles)
                roles.update(self.resolve_block_roles(raw_records, id_roles, width))
                layout = ", ".join(f"{col}:{roles[col]}" for col in sorted(roles))
                print(f"   欄位配置: {layout}")

                ingredients = [self.finalise_record(record, roles, config["name"]) for record in raw_records]

                with_cas = sum(1 for ing in ingredients if ing["cas_no"])
                with_limit = sum(1 for ing in ingredients if ing["max_conc_percent"] is not None)
                print(f"   ✓ 提取完成：{len(ingredients)} 條記錄 "
                      f"(CAS {with_cas}, 最大濃度 {with_limit}, 續行 {continuation_rows}, 已刪除條目 {skipped_deleted})")

                return {
                    "name": config["name"],
                    "pdf_file": pdf_path.name,
                    "pdf_path": str(pdf_path),
                    "table_start_page": start_page + 1,
                    "columns": {str(col): roles[col] for col in sorted(roles)},
                    "ingredients_count": len(ingredients),
                    "ingredients": ingredients,
                    "extraction_status": "completed",
                    "skipped_moved_or_deleted": skipped_deleted,
                }

            except ImportError:
                print("   ⚠️  pdfplumber未安裝，僅返回結構信息")
                return {
                    "name": config["name"],
                    "pdf_file": pdf_path.name,
                    "pdf_path": str(pdf_path),
                    "table_start_page": start_page + 1,
                    "ingredients_count": 0,
                    "ingredients": [],
                    "extraction_status": "pending",
                    "note": "需要安裝pdfplumber: pip install pdfplumber"
                }

        except Exception as e:
            print(f"   ❌ 提取失敗: {str(e)}")
            import traceback
            traceback.print_exc()
            return {
                "name": config["name"],
                "pdf_file": pdf_path.name,
                "error": str(e),
                "ingredients_count": 0,
                "ingredients": []
            }


if __name__ == "__main__":
    extractor = EUExtractor()
    result = extractor.run()
    print(f"\n提取結果摘要:")
    print(f"總記錄數: {result['metadata']['total_ingredients']}")
