"""
单元测试：CN 提取器的合并表格拆分

extract_prohibited_table() 的扫描会把《化妆品安全技术规范》的七张表连在一起，
split_merged_tables() 依序号重置把它们拆回去。这里验证四种情况：
已拆分的数据不动、单表不动、段数不符时只打标记、以及由真实提取结果
重新拼合后能拆回同样的每表条数。
"""

import copy
import json
import sys
import unittest
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from extractors.cn_extractor import MERGED_TABLE_ORDER, split_merged_tables  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTRACTED_CN = REPO_ROOT / 'data' / 'extracted' / 'CN' / 'extracted_latest.json'

# The six output tables, in PDF order (prohibited appears twice in MERGED_TABLE_ORDER)
TABLE_KEYS = list(dict.fromkeys(key for key, _, _ in MERGED_TABLE_ORDER))


def make_rows(count, start=1):
    """Rows with consecutive serial numbers, as the extractor emits them."""
    return [
        {
            'serial_number': str(start + i),
            'ingredient_name_cn': f'成分{start + i}',
            'ingredient_name_en': f'Ingredient {start + i}',
            'cas_no': None,
        }
        for i in range(count)
    ]


def make_tables(prohibited_rows, **other_rows):
    """A tables dict where only the given lists are populated."""
    tables = {key: {'ingredients': [], 'ingredients_count': 0} for key in TABLE_KEYS}
    tables['prohibited'] = {
        'ingredients': prohibited_rows,
        'ingredients_count': len(prohibited_rows),
    }
    for key, rows in other_rows.items():
        tables[key] = {'ingredients': rows, 'ingredients_count': len(rows)}
    return tables


class TestSplitMergedTables(unittest.TestCase):
    """测试 split_merged_tables"""

    def test_already_split_tables_are_unchanged(self):
        """已拆分（多张表都有数据）的字典原样返回"""
        tables = make_tables(make_rows(5), restricted=make_rows(3))
        snapshot = copy.deepcopy(tables)

        result = split_merged_tables(tables)

        self.assertIs(result, tables)
        self.assertEqual(result, snapshot)
        self.assertNotIn('extraction_status', result['prohibited'])

    def test_single_table_is_untouched(self):
        """序号单调递增的单表不是合并表，不加标记"""
        tables = make_tables(make_rows(10))
        snapshot = copy.deepcopy(tables)

        result = split_merged_tables(tables)

        self.assertIs(result, tables)
        self.assertEqual(result, snapshot)
        self.assertNotIn('extraction_status', result['prohibited'])
        for key in TABLE_KEYS[1:]:
            self.assertEqual(result[key]['ingredients'], [])

    def test_two_segments_are_marked_unsplit_and_kept(self):
        """段数与七张表不符时保留全部行，只打 merged_tables_unsplit 标记"""
        rows = make_rows(5) + make_rows(3)
        tables = make_tables(rows)
        expected_rows = copy.deepcopy(rows)

        result = split_merged_tables(tables)

        self.assertEqual(result['prohibited']['extraction_status'], 'merged_tables_unsplit')
        self.assertEqual(result['prohibited']['ingredients'], expected_rows)
        self.assertEqual(len(result['prohibited']['ingredients']), 8)
        for key in TABLE_KEYS[1:]:
            self.assertEqual(result[key]['ingredients'], [])

    def test_merged_real_extraction_resplits_to_same_counts(self):
        """由 data/extracted/CN 六张表重新拼合的列表能拆回相同的每表条数"""
        if not EXTRACTED_CN.is_file():
            self.skipTest(f'{EXTRACTED_CN} not present')

        with open(EXTRACTED_CN, encoding='utf-8') as handle:
            extracted = json.load(handle)
        source_tables = extracted.get('tables') or {}

        expected_counts = {}
        merged = []
        for key in TABLE_KEYS:
            rows = (source_tables.get(key) or {}).get('ingredients') or []
            if not rows:
                self.skipTest(f'table {key!r} is empty in {EXTRACTED_CN.name}')
            expected_counts[key] = len(rows)
            for row in rows:
                row = dict(row)
                row.pop('table', None)
                row.pop('source_table', None)
                merged.append(row)

        tables = make_tables(merged)
        result = split_merged_tables(tables)

        actual_counts = {key: len(result[key]['ingredients']) for key in TABLE_KEYS}
        self.assertEqual(actual_counts, expected_counts)
        self.assertEqual(sum(actual_counts.values()), len(merged))
        for key in TABLE_KEYS:
            self.assertEqual(result[key]['extraction_status'], 'completed')
            self.assertEqual(result[key]['ingredients_count'], expected_counts[key])
            self.assertTrue(all(row['table'] == key for row in result[key]['ingredients']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
