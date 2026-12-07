"""
CN (China) PDF Extractor

從中國《化妝品安全技術規範》(2015年版) PDF中提取法規數據。

數據來源：
- 化妝品安全技術規範（2015年版）
- 包含：1388項禁用組分、47項限用組分、310項準用組分

表格結構：
- 表2-1: 化妝品禁用組分 (1388項)
- 表2-2: 化妝品限用組分 (47項)
- 表3-1: 準用防腐劑 (51項)
- 表3-2: 準用防曬劑 (27項)
- 表3-3: 準用著色劑 (157項)
- 表3-4: 準用染髮劑 (75項)
"""

import re
from pathlib import Path
from typing import Dict, List, Any, Optional
from .base_extractor import BasePDFExtractor


# The STSC tables appear in the PDF in this order; each restarts its 序號 at 1.
# The prohibited-table sweep in extract_prohibited_table() captures all of them,
# so the merged list is split back apart at the serial-number resets.
MERGED_TABLE_ORDER = [
    ("prohibited", "表2-1 化妝品禁用組分", 1388),
    ("prohibited", "表2-2 化妝品禁用植（動）物組分", 98),
    ("restricted", "表3 化妝品限用組分", 47),
    ("preservatives", "表4 化妝品準用防腐劑", 51),
    ("uv_filters", "表5 化妝品準用防曬劑", 27),
    ("colorants", "表6 化妝品準用著色劑", 157),
    ("hair_dyes", "表7 化妝品準用染髮劑", 75),
]


# Header label fragments -> column roles for the STSC tables (first match wins).
# 表2-1/2-2: 序号 | 中文名称 | 英文名称(或拉丁学名)
# 表3: 序号 | 中文名称 | 英文名称 | INCI名称 | 适用及(或)使用范围 | 最大允许浓度 | 其他限制和要求 | 标签
# 表4: 序号 | 中文名称 | 英文名称 | INCI名称 | 最大允许浓度 | 使用范围和限制条件 | 标签
# 表5: 序号 | 中文名称 | 英文名称 | INCI名称 | 最大允许浓度 | 其他限制和要求 | 标签
# 表6: 序号 | 着色剂索引号 | 着色剂索引通用名 | 颜色 | 通用中文名 | 使用范围(1-4) | 其他限制和要求
# 表7: 序号 | 中文名称 | INCI名称 | 最大允许浓度(氧化型 / 非氧化型) | 其他限制和要求 | 标签
CN_HEADER_ROLES = [
    ("序号", "serial_number"),
    ("序號", "serial_number"),
    ("通用中文名", "ingredient_name_cn"),
    ("中文名称", "ingredient_name_cn"),
    ("中文名稱", "ingredient_name_cn"),
    ("英文名称", "ingredient_name_en"),
    ("拉丁文学名", "ingredient_name_en"),
    ("inci", "inci_name_listed"),
    ("generic name", "ci_generic_name"),
    ("索引通用名", "ci_generic_name"),
    ("索引号", "ci_number"),
    ("color index", "ci_number"),
    ("最大允许浓度", "max_concentration"),
    ("使用范围", "scope"),
    ("适用", "scope"),
    ("其他限制", "other_restrictions"),
    ("标签", "label_requirements"),
    ("颜色", "color"),
]

# Roles whose header spans several sub-columns (the sub-label is kept per column)
SPANNING_ROLES = {"scope", "max_concentration"}
NAME_ROLES = ("ingredient_name_cn", "ingredient_name_en", "inci_name_listed", "ci_number", "ci_generic_name")
HEADER_LABELS = {"中文名称", "中文名稱", "英文名称", "INCI名称", "物质名称", "序号", "序號"}


def _serial_number(ingredient: Dict[str, Any]) -> Optional[int]:
    try:
        return int(str(ingredient.get("serial_number", "")).strip())
    except ValueError:
        return None


def split_merged_tables(tables: Dict[str, Any]) -> Dict[str, Any]:
    """
    Split a merged CN "prohibited" ingredient list into the STSC tables.

    Only acts when the prohibited table is populated and every other table is
    empty. Returns the tables dict unchanged (with a status marker) if the
    serial-number resets do not line up with the seven expected tables.
    """
    prohibited = tables.get("prohibited") or {}
    ingredients = prohibited.get("ingredients") or []
    others_empty = all(
        not (tables.get(key) or {}).get("ingredients")
        for key, _, _ in MERGED_TABLE_ORDER if key != "prohibited"
    )
    if not ingredients or not others_empty:
        return tables

    segments: List[List[Dict[str, Any]]] = [[]]
    previous = None
    for ingredient in ingredients:
        number = _serial_number(ingredient)
        if number is not None and previous is not None and number < previous:
            segments.append([])
        segments[-1].append(ingredient)
        if number is not None:
            previous = number

    if len(segments) == 1:
        # Nothing merged: a genuine single-table extraction
        return tables

    if len(segments) != len(MERGED_TABLE_ORDER):
        print(f"   ⚠️  序號重置 {len(segments)} 段，與預期的 {len(MERGED_TABLE_ORDER)} 張表不符，保持合併狀態")
        prohibited["extraction_status"] = "merged_tables_unsplit"
        return tables

    for segment, (_, label, expected) in zip(segments, MERGED_TABLE_ORDER):
        # Row loss during extraction is tolerated; gaining rows is not
        if not (0.8 * expected <= len(segment) <= expected + 5):
            print(f"   ⚠️  {label}: 找到 {len(segment)} 條，預期約 {expected} 條，保持合併狀態")
            prohibited["extraction_status"] = "merged_tables_unsplit"
            return tables

    split: Dict[str, List[Dict[str, Any]]] = {}
    for segment, (key, label, _) in zip(segments, MERGED_TABLE_ORDER):
        for ingredient in segment:
            ingredient["table"] = key
            ingredient["source_table"] = label
        split.setdefault(key, []).extend(segment)

    for key, _, _ in MERGED_TABLE_ORDER:
        table = dict(tables.get(key) or {})
        table.pop("note", None)
        table["ingredients"] = split.get(key, [])
        table["ingredients_count"] = len(table["ingredients"])
        table["extraction_status"] = "completed"
        tables[key] = table

    print("   ✓ 已依序號重置將合併表格拆分為 " + ", ".join(
        f"{key}={len(split.get(key, []))}" for key in dict.fromkeys(k for k, _, _ in MERGED_TABLE_ORDER)))
    return tables


class CNExtractor(BasePDFExtractor):
    """中國法規PDF提取器"""

    def __init__(self):
        super().__init__("CN")

        # 表格配置
        self.table_configs = {
            "prohibited": {
                "name": "化妝品禁用組分",
                "table_number": "表2-1",
                "expected_count": 1388,
                "keywords": ["化妆品禁用组分", "表2-1", "序号", "化妆品原料名称"],
                "columns": ["序號", "化妝品原料名稱", "使用目的/理由"]
            },
            "restricted": {
                "name": "化妝品限用組分",
                "table_number": "表2-2",
                "expected_count": 47,
                "keywords": ["化妆品限用组分", "表2-2"],
                "columns": ["序號", "化妝品原料名稱", "使用範圍/限用條件", "最大允許濃度"]
            },
            "preservatives": {
                "name": "準用防腐劑",
                "table_number": "表3-1",
                "expected_count": 51,
                "keywords": ["准用防腐剂", "表3-1"],
                "columns": ["序號", "防腐劑名稱", "最大允許濃度", "使用範圍/限用條件"]
            },
            "uv_filters": {
                "name": "準用防曬劑",
                "table_number": "表3-2",
                "expected_count": 27,
                "keywords": ["准用防晒剂", "表3-2"],
                "columns": ["序號", "防曬劑名稱", "最大允許濃度"]
            },
            "colorants": {
                "name": "準用著色劑",
                "table_number": "表3-3",
                "expected_count": 157,
                "keywords": ["准用着色剂", "表3-3"],
                "columns": ["序號", "著色劑名稱", "色素索引號", "使用範圍"]
            },
            "hair_dyes": {
                "name": "準用染髮劑",
                "table_number": "表3-4",
                "expected_count": 75,
                "keywords": ["准用染发剂", "表3-4"],
                "columns": ["序號", "染髮劑名稱", "最大允許濃度"]
            }
        }

    def extract(self) -> Dict[str, Any]:
        """
        提取CN法規數據

        Returns:
            提取的數據字典
        """
        # 查找PDF文件
        pdf_files = self.find_pdf_files()

        if not pdf_files:
            print(f"❌ 未找到PDF文件: {self.raw_data_dir}")
            return {}

        pdf_path = pdf_files[0]  # 使用第一個PDF
        print(f"📄 處理文件: {pdf_path.name}")

        # 提取所有表格數據
        all_data = {}

        try:
            # 使用PyPDF2提取文本（pdfplumber在環境中不可用）
            print("\n使用PyPDF2提取文本...")
            texts = self.extract_text_pypdf2(pdf_path, start_page=0, end_page=100)

            # 提取各表格
            all_data["prohibited"] = self.extract_prohibited_table(texts)
            all_data["restricted"] = self.extract_restricted_table(texts)
            all_data["preservatives"] = self.extract_preservatives_table(texts)
            all_data["uv_filters"] = self.extract_uv_filters_table(texts)
            all_data["colorants"] = self.extract_colorants_table(texts)
            all_data["hair_dyes"] = {
                "table_name": self.table_configs["hair_dyes"]["name"],
                "table_number": self.table_configs["hair_dyes"]["table_number"],
                "expected_count": self.table_configs["hair_dyes"]["expected_count"],
                "ingredients_count": 0,
                "ingredients": [],
                "extraction_status": "pending",
            }

            all_data = split_merged_tables(all_data)

            # 計算總數
            total_count = sum(
                data.get("ingredients_count", 0)
                for data in all_data.values()
                if isinstance(data, dict)
            )

            print(f"\n✓ 提取完成，共 {total_count} 條記錄")

        except Exception as e:
            print(f"❌ 提取失敗: {str(e)}")
            import traceback
            traceback.print_exc()

        # 生成輸出
        output = {
            "jurisdiction": "CN",
            "source": "化妝品安全技術規範（2015年版）",
            "source_url": "https://www.nmpa.gov.cn/directory/web/nmpa/images/MjAxNcTqtdoyNji6xbmruOa4vbz+LnBkZg==.pdf",
            "pdf_path": str(pdf_path),
            "metadata": self.create_metadata(
                total_ingredients=sum(
                    data.get("ingredients_count", 0)
                    for data in all_data.values()
                    if isinstance(data, dict)
                ),
                source="NMPA - 化妝品安全技術規範（2015年版）",
                regulation="Safety and Technical Standards for Cosmetics (2015 Edition)",
                published_at="2015-12-23",
                effective_date="2016-12-01"
            ),
            "tables": all_data
        }

        # 保存結果
        self.save_json(output, "extracted_latest.json")

        return output

    # ------------------------------------------------------------------
    # Table structure helpers
    # ------------------------------------------------------------------

    def is_header_like_row(self, row: List[Any]) -> bool:
        """
        True when every non-empty cell is header vocabulary: a column label
        (序号 / 中文名称 / 最大允许浓度 ...), a bare sub-column number or a
        product-category label such as 各种化妆品. A data row (even a
        continuation row without 序号) has other content.
        """
        texts = [self.join_lines(self.cell_text(cell)) for cell in row]
        texts = [text for text in texts if text]
        if not texts:
            return False
        if all(re.fullmatch(r"\d", text) for text in texts):
            return True  # sub-column numbering row (1 2 3 4) of 表6
        strong = 0
        for text in texts:
            lowered = text.lower()
            if any(fragment in lowered for fragment in (frag for frag, _ in CN_HEADER_ROLES)) or text in ("物质名称", "限制"):
                strong += 1
                continue
            if re.fullmatch(r"\d", text):
                continue
            # product-category sub-labels: 各种化妆品 / 氧化型染发产品 ... (pure CJK, short)
            if re.search(r"化妆品|产品", text) and len(text) <= 16 and re.fullmatch(r"[一-鿿，、]+", text):
                continue
            return False
        return strong > 0

    def is_numbering_row(self, row: List[Any]) -> bool:
        """The sub-column numbering row (1 2 3 4) under a spanning header such as 表6 使用范围."""
        texts = [self.join_lines(self.cell_text(cell)) for cell in row]
        texts = [text for text in texts if text]
        return bool(texts) and all(re.fullmatch(r"\d", text) for text in texts)

    def is_sublabel_row(self, row: List[Any]) -> bool:
        """
        A row made only of product-category labels (各种化妆品 / 除眼部化妆品之外的
        其他化妆品 ...): the third header row of 表6, which names the numbered
        使用范围 sub-columns. Only trusted directly below a numbering row, since a
        continuation row of a data entry can carry the same vocabulary.
        """
        texts = [self.join_lines(self.cell_text(cell)) for cell in row]
        texts = [text for text in texts if text]
        return bool(texts) and all(
            re.search(r"化妆品|产品", text) and len(text) <= 16 and re.fullmatch(r"[一-鿿，、]+", text)
            for text in texts
        )

    def header_row_count(self, table: List[List[Any]]) -> int:
        """Leading header rows (one to three) before the first data row."""
        count = 0
        after_numbering = False
        for row in table:
            if str(row[0] or "").strip().isdigit():
                break
            if not self.is_header_like_row(row) and not (after_numbering and self.is_sublabel_row(row)):
                break
            count += 1
            after_numbering = self.is_numbering_row(row)
        return count

    def detect_columns(self, table: List[List[Any]], width: int) -> Dict[int, Dict[str, str]]:
        """
        column index -> {"role": ..., "label": most specific header label}.

        The STSC tables use two or three header rows (group label, column label,
        sub-column label). A column whose labels match no role inherits a
        spanning role (使用范围 / 最大允许浓度) from the column to its left.
        """
        header_rows = table[:self.header_row_count(table)]
        columns: Dict[int, Dict[str, str]] = {}
        for col in range(width):
            labels = []
            for row in header_rows:
                label = self.join_lines(self.cell_text(row[col])) if col < len(row) else ""
                if label:
                    labels.append(label)
            role = None
            for label in labels:
                lowered = label.lower()
                role = next((r for fragment, r in CN_HEADER_ROLES if fragment in lowered), None)
                if role:
                    break
            sublabel = next((lb for lb in reversed(labels) if not lb.isdigit()), "")
            if role is None and labels and col > 0 and columns.get(col - 1, {}).get("role") in SPANNING_ROLES:
                role = columns[col - 1]["role"]
            if role:
                columns[col] = {"role": role, "label": sublabel}
        if not any(info["role"] == "serial_number" for info in columns.values()):
            columns[0] = {"role": "serial_number", "label": "序号"}
        return columns

    # Cell text comes from extract_tables(TEXT_SETTINGS_SUBSCRIPTS): subscript digits
    # sit on their baseline ('C10-13', 'Na2O') and a line that wrapped between words
    # keeps its trailing space, so join_lines can tell 'and ' + 'salts' from
    # 'hydroxyquinoli' + 'nium)' (wrap_hints).
    def clean_name(self, text: str) -> str:
        return self.strip_footnote_marker(self.clean_text(
            self.join_lines(self.merge_subscript_lines(text), join_fragments=True, wrap_hints=True)))

    def clean_field(self, text: str) -> str:
        return self.clean_text(self.join_lines(self.merge_subscript_lines(text), wrap_hints=True))

    TICK_CHARS = "＋+√✓"

    def scope_value(self, cleaned: str, label: str) -> str:
        """
        The value of one 使用范围 sub-column cell.

        A tick (＋ / + / √ / ✓, possibly with stray whitespace) means "allowed in
        <sub-column label>" and becomes that label as it is. A cell that only
        repeats a column label (a header row read as data) carries no value.
        """
        if not cleaned.strip(self.TICK_CHARS + " "):
            return label
        if cleaned in (label, "使用范围", "适用及(或)使用范围", "适用及（或）使用范围"):
            return ""
        return cleaned

    def finalise_row(self, raw: Dict[str, Any], columns: Dict[int, Dict[str, str]]) -> Dict[str, Any]:
        """Collapse the raw cells of one entry (plus its continuation rows) into a record."""
        by_role: Dict[str, List[str]] = {}
        for col, text in sorted(raw["cells"].items()):
            info = columns.get(col)
            if not info or not text:
                continue
            role, label = info["role"], info["label"]
            cleaned = self.clean_name(text) if role in NAME_ROLES else self.clean_field(text)
            multi_column = sum(1 for c in columns.values() if c["role"] == role) > 1
            if role == "scope":
                value = self.scope_value(cleaned, label)
                if not value:
                    continue
                if value == label or not (multi_column and label):
                    cleaned = value  # a tick already names its sub-column; never re-prefix it
                else:
                    cleaned = f"{label}: {value}"
            elif role in SPANNING_ROLES and label and multi_column:
                cleaned = f"{label}: {cleaned}"
            by_role.setdefault(role, []).append(cleaned)

        def joined(role: str, sep: str = "; ") -> str:
            return sep.join(part for part in by_role.get(role, []) if part)

        cn_name = joined("ingredient_name_cn", " ")
        en_name = joined("ingredient_name_en", " ")
        inci_listed = joined("inci_name_listed", " ")
        ci_number = joined("ci_number", " ")
        ci_generic = joined("ci_generic_name", " ")

        if not en_name:
            # 表7 has no English column (INCI only); 表6 is keyed by Colour Index number.
            # A row with no Latin name at all (表7 #75 "其他允许用于染发产品的着色剂") keeps the Chinese text.
            en_name = inci_listed or ci_number or ci_generic or cn_name
        if not cn_name:
            cn_name = ci_number

        cas_no = (self.extract_cas_number(joined("ingredient_name_en", " "))
                  or self.extract_cas_number(inci_listed)
                  or self.extract_cas_number(joined("ingredient_name_cn", " ")))

        scope = joined("scope")
        max_conc_text = joined("max_concentration")
        other = joined("other_restrictions")
        label_req = joined("label_requirements")
        color = joined("color")

        parts = []
        if ci_generic:
            parts.append(f"C.I. generic name: {ci_generic}")
        if color:
            parts.append(f"颜色: {color}")
        if scope:
            parts.append(f"使用范围: {scope}")
        if max_conc_text:
            parts.append(f"最大允许浓度: {max_conc_text}")
        if other:
            parts.append(f"其他限制和要求: {other}")
        if label_req:
            parts.append(f"标签: {label_req}")
        if inci_listed and inci_listed.lower() != en_name.lower():
            parts.append(f"INCI名称: {inci_listed}")

        record: Dict[str, Any] = {
            "serial_number": raw["serial"],
            "ingredient_name_cn": cn_name,
            "ingredient_name_en": en_name,
            "cas_no": cas_no,
            "table": "prohibited",
        }
        if inci_listed:
            record["inci_name_listed"] = inci_listed
        if ci_number:
            record["ci_number"] = ci_number
        if ci_generic:
            record["ci_generic_name"] = ci_generic
        if color:
            record["color"] = color
        if scope:
            record["scope"] = scope
        if "max_concentration" in by_role:
            record["max_concentration"] = max_conc_text
            # Ceiling (and floor when the cell lists several product types),
            # see BasePDFExtractor.limit_fields
            record.update(self.limit_fields(max_conc_text))
        if other:
            record["other_restrictions"] = other
        if label_req:
            record["label_requirements"] = label_req
        if parts:
            record["conditions"] = " | ".join(parts)
        return record

    def extract_prohibited_table(self, texts: List[str]) -> Dict[str, Any]:
        """提取禁用組分表"""
        print("\n提取表2-1: 化妝品禁用組分...")

        config = self.table_configs["prohibited"]

        # 查找表格開始頁
        start_page = self.find_table_start(texts, config["keywords"])

        if start_page is None:
            print(f"⚠️  未找到 {config['name']} 表格")
            return {
                "table_name": config["name"],
                "table_number": config["table_number"],
                "ingredients_count": 0,
                "ingredients": [],
                "note": "PDF結構複雜，需要在支持pdfplumber的環境中提取"
            }

        print(f"   表格開始於第 {start_page + 1} 頁")

        # 使用pdfplumber提取表格
        try:
            import pdfplumber

            pdf_files = self.find_pdf_files()
            pdf_path = pdf_files[0]

            raw_entries: List[Any] = []  # (raw row, column roles) for every entry, in PDF order
            continuation_rows = 0

            with pdfplumber.open(str(pdf_path)) as pdf:
                # 從第12頁開始到第250頁（估計表格範圍）；所有 STSC 表格依序出現，
                # 每張表的序號重新從 1 起算，之後由 split_merged_tables() 拆分
                for page_num in range(11, min(250, len(pdf.pages))):
                    page = pdf.pages[page_num]
                    # subscripts back on their baseline, trailing space glyphs kept (see clean_name)
                    tables = page.extract_tables(self.TEXT_SETTINGS_SUBSCRIPTS)

                    for table in tables:
                        if not table or len(table) < 2:
                            continue

                        # 檢查是否是目標表格（表頭以序號開始）
                        header = table[0]
                        if not (len(header) >= 3 and ('序号' in str(header[0]) or '序號' in str(header[0]))):
                            continue

                        width = max(len(row) for row in table)
                        columns = self.detect_columns(table, width)
                        serial_col = next(col for col, info in columns.items() if info["role"] == "serial_number")
                        name_cols = [col for col, info in columns.items() if info["role"] in NAME_ROLES]

                        # 提取數據行
                        for row in table[self.header_row_count(table):]:
                            cells = {col: self.cell_text(row[col]) for col in range(min(len(row), width))}
                            cells = {col: text for col, text in cells.items() if text}
                            if not cells:
                                continue

                            serial_number = self.clean_text(cells.get(serial_col, ""))
                            name_text = " ".join(self.clean_text(cells[col]) for col in name_cols if col in cells)

                            # 跳過表頭重複
                            if any(self.clean_text(cells.get(col, "")) in HEADER_LABELS for col in name_cols) and not serial_number:
                                continue

                            # 新條目：有序號；或無序號但以 (1)/(2)/(a) 等標記開頭的分項
                            is_sub_item = bool(re.match(r"^\(\s*[0-9a-z]{1,2}\s*\)", name_text))
                            if serial_number.isdigit() or (not raw_entries) or is_sub_item:
                                raw_entries.append(({"serial": serial_number, "cells": cells}, columns))
                                continue

                            # 無序號：上一條目的續行（跨頁斷行，或同一條目的續列）
                            if raw_entries:
                                continuation_rows += 1
                                target = raw_entries[-1][0]["cells"]
                                for col, text in cells.items():
                                    target[col] = (target[col] + "\n" + text) if col in target else text

                    # 進度顯示
                    if page_num % 20 == 0:
                        print(f"   已掃描到第 {page_num + 1} 頁，找到 {len(raw_entries)} 條記錄...")

            ingredients = [self.finalise_row(raw, columns) for raw, columns in raw_entries]

            print(f"   ✓ 提取完成：{len(ingredients)} 條記錄（續行 {continuation_rows}）")

            return {
                "table_name": config["name"],
                "table_number": config["table_number"],
                "expected_count": config["expected_count"],
                "ingredients_count": len(ingredients),
                "ingredients": ingredients,
                "extraction_status": "completed"
            }

        except ImportError:
            print("   ⚠️  pdfplumber未安裝，僅返回結構信息")
            return {
                "table_name": config["name"],
                "table_number": config["table_number"],
                "expected_count": config["expected_count"],
                "ingredients_count": 0,
                "ingredients": [],
                "extraction_status": "pending",
                "note": "需要安裝pdfplumber: pip install pdfplumber"
            }
        except Exception as e:
            print(f"   ❌ 提取失敗: {str(e)}")
            return {
                "table_name": config["name"],
                "table_number": config["table_number"],
                "expected_count": config["expected_count"],
                "ingredients_count": 0,
                "ingredients": [],
                "extraction_status": "error",
                "error": str(e)
            }

    def extract_restricted_table(self, texts: List[str]) -> Dict[str, Any]:
        """提取限用組分表"""
        print("\n提取表2-2: 化妝品限用組分...")

        config = self.table_configs["restricted"]

        return {
            "table_name": config["name"],
            "table_number": config["table_number"],
            "expected_count": config["expected_count"],
            "ingredients_count": 0,
            "ingredients": [],
            "extraction_status": "pending",
            "note": "需要在本地環境或CI中使用pdfplumber提取完整表格數據"
        }

    def extract_preservatives_table(self, texts: List[str]) -> Dict[str, Any]:
        """提取準用防腐劑表"""
        print("\n提取表3-1: 準用防腐劑...")

        config = self.table_configs["preservatives"]

        return {
            "table_name": config["name"],
            "table_number": config["table_number"],
            "expected_count": config["expected_count"],
            "ingredients_count": 0,
            "ingredients": [],
            "extraction_status": "pending",
            "note": "需要在本地環境或CI中使用pdfplumber提取完整表格數據"
        }

    def extract_uv_filters_table(self, texts: List[str]) -> Dict[str, Any]:
        """提取準用防曬劑表"""
        print("\n提取表3-2: 準用防曬劑...")

        config = self.table_configs["uv_filters"]

        return {
            "table_name": config["name"],
            "table_number": config["table_number"],
            "expected_count": config["expected_count"],
            "ingredients_count": 0,
            "ingredients": [],
            "extraction_status": "pending",
            "note": "需要在本地環境或CI中使用pdfplumber提取完整表格數據"
        }

    def extract_colorants_table(self, texts: List[str]) -> Dict[str, Any]:
        """提取準用著色劑表"""
        print("\n提取表3-3: 準用著色劑...")

        config = self.table_configs["colorants"]

        return {
            "table_name": config["name"],
            "table_number": config["table_number"],
            "expected_count": config["expected_count"],
            "ingredients_count": 0,
            "ingredients": [],
            "extraction_status": "pending",
            "note": "需要在本地環境或CI中使用pdfplumber提取完整表格數據"
        }


if __name__ == "__main__":
    extractor = CNExtractor()
    result = extractor.run()
    print(f"\n提取結果摘要:")
    print(f"總記錄數: {result['metadata']['total_ingredients']}")
