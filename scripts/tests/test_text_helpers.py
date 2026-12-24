"""
单元测试：提取器的文字清理辅助函数（不需要 PDF）

- BasePDFExtractor.join_lines：依行尾空格判断「词间换行」与「词中换行」，
  下标数字行并回基线（merge_subscript_lines）
- CNExtractor：表6 使用范围子栏的勾选值与表头处理
- asean_extractor：Symbol 字型私用区字符对应、CAS 索引式名称后的新名称不被接回
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from extractors.base_extractor import BasePDFExtractor  # noqa: E402
from extractors.cn_extractor import CNExtractor  # noqa: E402
from extractors import asean_extractor  # noqa: E402


class TestJoinLines(unittest.TestCase):
    """join_lines 与 is_mid_word_wrap"""

    def test_default_behaviour_inserts_spaces(self):
        self.assertEqual(BasePDFExtractor.join_lines("Quinolin-8-ol and\nbis(8-hydroxyquinoli\nnium) sulfate"),
                         "Quinolin-8-ol and bis(8-hydroxyquinoli nium) sulfate")

    def test_hyphen_slash_and_cjk_breaks_join_without_space(self):
        self.assertEqual(BasePDFExtractor.join_lines("2-Chloro-\n6-ethylamino"), "2-Chloro-6-ethylamino")
        self.assertEqual(BasePDFExtractor.join_lines("A /\nB"), "A /B")
        self.assertEqual(BasePDFExtractor.join_lines("氯代C10-13\n烷烃"), "氯代C10-13烷烃")

    def test_mid_word_wrap_is_rejoined_when_the_line_has_no_trailing_space(self):
        # Trailing space glyph on 'and ' -> word boundary; none after 'hydroxyquinoli' -> broken word
        text = "Quinolin-8-ol and \nbis(8-hydroxyquinoli\nnium) sulfate "
        self.assertEqual(BasePDFExtractor.join_lines(text, wrap_hints=True),
                         "Quinolin-8-ol and bis(8-hydroxyquinolinium) sulfate")
        self.assertEqual(BasePDFExtractor.join_lines("2,4-Diamino-pyrimid\nine-3-oxide ", wrap_hints=True),
                         "2,4-Diamino-pyrimidine-3-oxide")
        self.assertEqual(
            BasePDFExtractor.join_lines("1,3-Bis(hydroxymeth\nyl)imidazolidine-2-th\nione ", wrap_hints=True),
            "1,3-Bis(hydroxymethyl)imidazolidine-2-thione")
        self.assertEqual(BasePDFExtractor.join_lines("6-Methoxy-2-methylamino-3-aminopyri\ndine HCl", wrap_hints=True),
                         "6-Methoxy-2-methylamino-3-aminopyridine HCl")

    def test_all_caps_glossary_name_broken_before_a_slash(self):
        text = "BUTYLPARABEN/PROPYLPARABE\nN/SODIUM \nPROPOYLPARABEN"
        self.assertEqual(BasePDFExtractor.join_lines(text, wrap_hints=True),
                         "BUTYLPARABEN/PROPYLPARABEN/SODIUM PROPOYLPARABEN")

    def test_justified_text_without_trailing_spaces_keeps_its_spaces(self):
        # Justified paragraphs drop the trailing space glyph too: plain words are never glued
        text = "(CAS No. 91995-34-5), except if the full\nrefining history is known and it is not a\ncarcinogen"
        self.assertEqual(BasePDFExtractor.join_lines(text, wrap_hints=True),
                         "(CAS No. 91995-34-5), except if the full refining history is known and it is not a carcinogen")
        self.assertEqual(BasePDFExtractor.join_lines("(CAS No. 94733-08-1), if they\ncontain> 3 % (w/w) DMSO\nextract",
                                                     wrap_hints=True),
                         "(CAS No. 94733-08-1), if they contain> 3 % (w/w) DMSO extract")

    def test_chemical_token_followed_by_a_stopword_is_not_glued(self):
        self.assertEqual(BasePDFExtractor.join_lines("2-naphthol\nand its salts", wrap_hints=True),
                         "2-naphthol and its salts")
        self.assertFalse(BasePDFExtractor.is_mid_word_wrap("2-naphthol", "and its salts"))
        self.assertFalse(BasePDFExtractor.is_mid_word_wrap("(CAS No. 72-20-8)", "butadiene"))  # head ends in ')'
        self.assertFalse(BasePDFExtractor.is_mid_word_wrap("-n-hex", "ane"))  # joined token too short
        self.assertTrue(BasePDFExtractor.is_mid_word_wrap("1,6-Di(4-amidinophenoxy)-n-hexan", "e and its salts"))

    def test_trailing_space_always_means_a_word_boundary(self):
        self.assertEqual(BasePDFExtractor.join_lines("2-naphthalenyl)amin \no)carbonyl", wrap_hints=True),
                         "2-naphthalenyl)amin o)carbonyl")

    def test_join_fragments_still_joins_short_fragment_lines(self):
        self.assertEqual(BasePDFExtractor.join_lines("1,4-dioxan\ne", join_fragments=True), "1,4-dioxane")


class TestMergeSubscriptLines(unittest.TestCase):
    def test_digit_lines_go_back_to_their_placeholders(self):
        self.assertEqual(BasePDFExtractor.merge_subscript_lines("Alkyl(C -C )\n12 22\ntrimethyl"),
                         "Alkyl(C12-C22)\ntrimethyl")
        self.assertEqual(BasePDFExtractor.merge_subscript_lines("NaO\n2"), "NaO2")

    def test_unmatched_digit_lines_are_left_alone(self):
        text = "Alkanes,C monochloro (CAS No. 85535-84-8)\n10-13"
        self.assertEqual(BasePDFExtractor.merge_subscript_lines(text), text)


class TestCNScopeHandling(unittest.TestCase):
    """表6 使用范围 1-4 子栏"""

    @classmethod
    def setUpClass(cls):
        cls.extractor = CNExtractor()

    COLUMNS = {
        0: {"role": "serial_number", "label": "序号"},
        1: {"role": "ci_number", "label": "着色剂索引号 (Color Index)"},
        2: {"role": "ci_generic_name", "label": "着色剂索引通用名 (C.I. generic name)"},
        3: {"role": "color", "label": "颜色"},
        4: {"role": "ingredient_name_cn", "label": "着色剂索引通用中文名"},
        5: {"role": "scope", "label": "各种化妆品"},
        6: {"role": "scope", "label": "除眼部化妆品之外的其他化妆品"},
        7: {"role": "scope", "label": "专用于不与粘膜接触的化妆品"},
        8: {"role": "scope", "label": "专用于仅和皮肤暂时接触的化妆品"},
        9: {"role": "other_restrictions", "label": "其他限制和要求"},
    }

    def finalise(self, cells):
        raw = {"serial": "9", "cells": dict(cells)}
        return self.extractor.finalise_row(raw, self.COLUMNS)

    def test_scope_value(self):
        label = "各种化妆品"
        for tick in ("＋", "+", "√", "✓", "＋ ", " + "):
            self.assertEqual(self.extractor.scope_value(tick, label), label)
        self.assertEqual(self.extractor.scope_value(label, label), "")           # repeats the column label
        self.assertEqual(self.extractor.scope_value("使用范围", label), "")      # header text read as data
        self.assertEqual(self.extractor.scope_value("发用产品", "使用范围"), "发用产品")

    def test_tick_maps_to_its_sub_column_label_without_prefix(self):
        record = self.finalise({0: "9 ", 1: " CI 12085 (2) ", 2: "PIGMENT RED 4 ", 3: "红 ", 4: "颜料红 4 ", 5: "＋ "})
        self.assertEqual(record["scope"], "各种化妆品")
        self.assertIn("使用范围: 各种化妆品", record["conditions"])
        self.assertNotIn("使用范围: 使用范围", record["conditions"])
        self.assertNotIn("＋", record["conditions"])

        record = self.finalise({0: "1 ", 1: " CI 10006 ", 2: "PIGMENT GREEN 8 ", 3: "绿 ", 4: "颜料绿 8 ", 8: "＋ \n "})
        self.assertEqual(record["scope"], "专用于仅和皮肤暂时接触的化妆品")

    def test_header_vocabulary_in_a_scope_cell_is_no_value(self):
        record = self.finalise({0: "7 ", 1: " CI 11920 ", 2: "FOOD ORANGE 3 ", 3: "橙 ", 4: "食品橙 3 ", 5: "使用范围"})
        self.assertNotIn("scope", record)
        self.assertNotIn("使用范围", record["conditions"])

    def test_sublabel_row_counts_as_header_only_after_a_numbering_row(self):
        header = ["序号 ", "着色剂索引号 \n(Color Index) ", "着色剂索引通用名 ", "颜色 ", "通用中文名 ", "使用范围 ", None, None, None, "其他限制和要求 "]
        numbering = [None, None, None, None, None, "1 ", "2 ", "3 ", "4 ", None]
        sublabels = [None, None, None, None, None, "各种 \n化妆品 ", "除眼部化妆\n品之外的其\n他化妆品 ", "专用于不与\n粘膜接触的\n化妆品 ", "专用于仅和\n皮肤暂时接\n触的化妆品 ", None]
        data = ["1 ", " CI 10006 ", "PIGMENT GREEN 8 ", "绿 ", "颜料绿 8 ", " ", " ", " ", "＋ ", " "]
        self.assertEqual(self.extractor.header_row_count([header, numbering, sublabels, data]), 3)
        # the same vocabulary straight after a data row is a continuation row, not a header
        continuation = ["", "", "", "", "", "", "", "", "", "化妆品"]
        self.assertEqual(self.extractor.header_row_count([header, data, continuation]), 1)
        self.assertEqual(self.extractor.header_row_count([header, sublabels, data]), 1)

    def test_detect_columns_labels_every_scope_sub_column(self):
        header = ["序号 ", "着色剂索引号 \n(Color Index) ", "着色剂索引通用名 ", "颜色 ", "通用中文名 ", "使用范围 ", None, None, None, "其他限制和要求 "]
        numbering = [None, None, None, None, None, "1 ", "2 ", "3 ", "4 ", None]
        sublabels = [None, None, None, None, None, "各种 \n化妆品 ", "除眼部化妆\n品之外的其\n他化妆品 ", "专用于不与\n粘膜接触的\n化妆品 ", "专用于仅和\n皮肤暂时接\n触的化妆品 ", None]
        data = ["1 ", " CI 10006 ", "PIGMENT GREEN 8 ", "绿 ", "颜料绿 8 ", " ", " ", " ", "＋ ", " "]
        columns = self.extractor.detect_columns([header, numbering, sublabels, data], 10)
        self.assertEqual([columns[c]["role"] for c in (5, 6, 7, 8)], ["scope"] * 4)
        self.assertEqual([columns[c]["label"] for c in (5, 6, 7, 8)],
                         ["各种化妆品", "除眼部化妆品之外的其他化妆品", "专用于不与粘膜接触的化妆品", "专用于仅和皮肤暂时接触的化妆品"])


class TestASEANHelpers(unittest.TestCase):
    def test_symbol_font_glyphs_are_mapped(self):
        chars = [
            {"text": "", "x0": 0, "x1": 5, "fontname": "BCEEEE+SymbolMT"},
            {"text": "-", "x0": 5, "x1": 8, "fontname": "Arial"},
            {"text": "S", "x0": 8, "x1": 13, "fontname": "Arial"},
        ]
        self.assertEqual(asean_extractor._line_text(chars, 9.0), "α-S")
        self.assertEqual(asean_extractor._char_text({"text": "", "fontname": "SymbolMT"}), "μ")
        self.assertEqual(asean_extractor._char_text({"text": "", "fontname": "SymbolMT"}), "≤")
        # a private-use glyph from another font is left as it is
        self.assertEqual(asean_extractor._char_text({"text": "", "fontname": "Wingdings"}), "")

    def test_cas_index_name_is_not_glued_to_the_glossary_name(self):
        self.assertEqual(
            asean_extractor._segment_lines("Phenol, 2-Chloro-6-(ethylamino)-4-nitro-\n2-Chloro-6-ethylamino-4-nitrophenol"),
            ["Phenol, 2-Chloro-6-(ethylamino)-4-nitro-", "2-Chloro-6-ethylamino-4-nitrophenol"])
        self.assertEqual(asean_extractor._segment_lines("1,3-Benzenediol, 4-chloro-\n4-Chlororesorcinol"),
                         ["1,3-Benzenediol, 4-chloro-", "4-Chlororesorcinol"])
        # a hyphen break inside one name is still re-joined
        self.assertEqual(asean_extractor._segment_lines("Ammonium benzoate (CAS No.1863-63-\n4)/"),
                         ["Ammonium benzoate (CAS No.1863-63-4)/"])
        self.assertEqual(asean_extractor._segment_lines("5,7-dihydroxy-3-(4-hydroxyphenyl)-4-\nbenzopyrone"),
                         ["5,7-dihydroxy-3-(4-hydroxyphenyl)-4-benzopyrone"])


if __name__ == "__main__":
    unittest.main()
