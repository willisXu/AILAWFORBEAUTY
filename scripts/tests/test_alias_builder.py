"""
单元测试：convert_extracted_to_parsed.build_aliases 的别名规则

官方表格把多个名称写在同一单元格、CN 另有 INCI名称栏、ASEAN/CA 带 synonyms；
这里验证拆分、清理、变体与过滤规则，以及对真实提取结果的几条关键断言
（CN Phenoxyethanol、EU Sodium Benzoate、ASEAN Isopropylparaben）。
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from convert_extracted_to_parsed import (  # noqa: E402
    ALIAS_CAP,
    alias_sources,
    build_aliases,
    map_to_frontend_format,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def aliases(inci_name, *sources):
    """sources: 字符串（硬拆分）或 (字符串, soft_split) 元组"""
    pairs = [s if isinstance(s, tuple) else (s, False) for s in sources]
    return build_aliases(inci_name, pairs)[0]


class SplittingTests(unittest.TestCase):
    def test_semicolon_and_qualifiers(self):
        self.assertEqual(aliases('Clofenotane (INN); DDT (ISO)'), ['Clofenotane', 'DDT'])

    def test_semicolon_list_keeps_parts_not_whole(self):
        self.assertEqual(
            aliases('BENZOIC ACID; SODIUM BENZOATE', 'Benzoic acid and its sodium salt'),
            ['BENZOIC ACID', 'SODIUM BENZOATE', 'Benzoic acid and its sodium salt'],
        )

    def test_bare_slash_only_in_upper_case_strings(self):
        self.assertEqual(
            aliases('BUTYLPARABEN/PROPYLPARABEN/SODIUM PROPYLPARABEN'),
            ['BUTYLPARABEN', 'PROPYLPARABEN', 'SODIUM PROPYLPARABEN'],
        )
        self.assertEqual(
            aliases('X', 'Cannabis Sativa Flower/Leaf/Stem Extract; Directive 96/29/Euratom'),
            ['Cannabis Sativa Flower/Leaf/Stem Extract', 'Directive 96/29/Euratom'],
        )

    def test_spaced_slash_splits_mixed_case(self):
        self.assertEqual(aliases('p-Hydroxyanisole', 'Hydroquinone methylether / Mequinol'),
                         ['Hydroquinone methylether', 'Mequinol'])
        self.assertEqual(aliases('CI 42053/ FAST GREEN FCF'), ['CI 42053', 'CI42053', 'FAST GREEN FCF'])

    def test_no_split_inside_parentheses(self):
        # the ';' inside the brackets does not split the cell; the bracketed name is still found
        self.assertEqual(aliases('2-Aminophenol (o-Aminophenol; CI 76520) and its salts'),
                         ['2-Aminophenol (o-Aminophenol; CI 76520)', '2-Aminophenol', 'o-Aminophenol'])

    def test_cas_notes_are_removed_before_splitting(self):
        self.assertEqual(aliases('Aristolochic acid and its salts(CAS No. 475-80-9 / CAS No. 15918-62-4)'),
                         ['Aristolochic acid and its salts', 'Aristolochic acid'])
        self.assertEqual(aliases('Benzatropine (INN) (CAS No. 86-13-5)and its salts'),
                         ['Benzatropine and its salts', 'Benzatropine'])


class SoftSplitTests(unittest.TestCase):
    """CN INCI名称栏：',' / ' and ' / ': ' 只在每段都明显是独立名称时拆，整串保留"""

    def test_comma_list_keeps_whole_and_parts(self):
        self.assertEqual(
            aliases('Quinolin-8-ol and bis(8-hydroxyquinolinium) sulfate', ('Oxyquinoline, oxyquinoline sulfate', True)),
            ['Oxyquinoline, oxyquinoline sulfate', 'Oxyquinoline', 'oxyquinoline sulfate'],
        )

    def test_salt_fragments_are_dropped(self):
        self.assertEqual(aliases('Benzalkonium chloride, bromide and saccharinate',
                                 ('Benzalkonium chloride, bromide and saccharinate', True)),
                         ['Benzalkonium chloride'])

    def test_locant_comma_is_not_a_separator(self):
        self.assertEqual(aliases('Bronopol (INN)', ('2-Bromo-2-nitropropane-1, 3-diol', True)),
                         ['Bronopol', '2-Bromo-2-nitropropane-1, 3-diol', '2-Bromo-2-nitropropane-1,3-diol'])
        self.assertEqual(aliases('N,N-bis(2-hydroxyethyl)-p-phenylenediamine sulfate',
                                 ('N,N-bis(2-hydroxyethyl)-p-phenylenediamine sulfate', True)), [])

    def test_inverted_cas_names_are_never_split(self):
        self.assertEqual(aliases('Toluene', ('Benzene, methyl-', True)), ['Benzene, methyl-'])
        self.assertEqual(aliases('Salicylic acid', 'Benzoic acid, 2-hydroxy-'), ['Benzoic acid, 2-hydroxy-'])

    def test_descriptive_phrases_are_not_split(self):
        listed = 'Chlorhexidine and its digluconate, diacetate and dihydrochloride'
        # the whole string stays, "X and its ..." gives X, nothing is split at the commas
        self.assertEqual(aliases('Chlorhexidine', (listed, True)), [listed])
        # the INCI name is processed first: its INN-stripped form comes before the listed string
        self.assertEqual(aliases('Chlorhexidine (INN)', (listed, True)), ['Chlorhexidine', listed])
        mixture = 'Mixture of methylchloroisothiazolinone and methylisothiazolinone with magnesium chloride'
        self.assertEqual(aliases('Kathon CG', (mixture, True)), [mixture])

    def test_colon_splits_name_from_description(self):
        self.assertEqual(aliases('Talc: hydrated magnesium silicate', ('Talc: hydrated magnesium silicate', True)),
                         ['Talc', 'hydrated magnesium silicate'])


class VariantTests(unittest.TestCase):
    def test_and_its_salts_gives_the_head(self):
        self.assertEqual(aliases('Lead and its compounds'), ['Lead'])
        self.assertEqual(aliases('Basic Green 4 (malachite green and its salts)'),
                         ['malachite green and its salts', 'malachite green'])

    def test_nano_record_only_accepts_nano_aliases(self):
        self.assertEqual(aliases('Hydroxyapatite (nano)', 'Hydroxyapatite'), ['Hydroxyapatite [nano]'])
        self.assertEqual(aliases('TITANIUM DIOXIDE (NANO)', 'Titanium dioxide (nano)'), ['TITANIUM DIOXIDE [NANO]'])

    def test_colour_index_variants(self):
        self.assertEqual(aliases('CI 10006', 'CI 10006', 'PIGMENT GREEN 8'), ['CI10006', 'PIGMENT GREEN 8'])
        self.assertEqual(aliases('1-Methoxy-2,4-diaminobenzene', '2,4-diaminoanisole; Cl 76050'),
                         ['2,4-diaminoanisole', 'CI 76050', 'CI76050'])

    def test_trailing_abbreviation(self):
        self.assertEqual(aliases('3-Iodo-2-propynylbutylcarbamate', 'Iodopropynyl butylcarbamate (IPBC)'),
                         ['Iodopropynyl butylcarbamate (IPBC)', 'Iodopropynyl butylcarbamate', 'IPBC'])

    def test_wrapping_parentheses_and_footnotes(self):
        self.assertEqual(aliases('6-Methoxy-m-toluidine; (p-Cresidine)'), ['6-Methoxy-m-toluidine', 'p-Cresidine'])
        self.assertEqual(aliases('(1) Boric acid'), ['Boric acid'])
        self.assertEqual(aliases('Nickel boride (NiB) [1]; Dinickel boride [2]'), ['Nickel boride (NiB)', 'Dinickel boride'])


class BracketedNameTests(unittest.TestCase):
    """官方表把通用名写在化学名后面的括号里；成分表填的是通用名，查不到就会漏判禁用成分"""

    def test_common_name_after_the_chemical_name(self):
        self.assertEqual(aliases('1,4-Dihydroxybenzene (Hydroquinone)'), ['1,4-Dihydroxybenzene', 'Hydroquinone'])
        self.assertEqual(aliases('Isobutyl 4-hydroxybenzoate (INCI: Isobutylparaben)'),
                         ['Isobutyl 4-hydroxybenzoate', 'Isobutylparaben'])
        self.assertEqual(aliases('2-Chloro-6-methylpyrimidin-4-yldimethylamine (crimidine-ISO)'),
                         ['2-Chloro-6-methylpyrimidin-4-yldimethylamine', 'crimidine'])

    def test_brackets_before_and_its_salts(self):
        self.assertEqual(aliases('Tretinoin (retinoic acid) and its salts'),
                         ['Tretinoin (retinoic acid)', 'Tretinoin', 'retinoic acid'])

    def test_several_names_in_one_bracket(self):
        self.assertEqual(aliases('1,1-Bis(dimethylaminomethyl)propyl benzoate (amydricaine, alypine)'),
                         ['1,1-Bis(dimethylaminomethyl)propyl benzoate', 'amydricaine', 'alypine'])
        self.assertEqual(aliases("2,2'-Bioxirane (1,2:3,4-Diepoxybutane)"), ["2,2'-Bioxirane", '1,2:3,4-Diepoxybutane'])

    def test_plant_parts_and_descriptions_are_not_names(self):
        # only the seed is prohibited: the plant itself must not become an alias
        self.assertEqual(aliases('Sophora flavescens Ait. (seed)'), [])
        for name in ('Fig leaf absolute (Ficus carica)', 'Turpentine gum (Pinus spp.)', 'Chloroprene (stabilized)',
                     'Lobelia L, (Campanulaceae)', 'Limonene (see note 17)',
                     'Aconitine (principal alkaloid of Aconitum napellus L.)'):
            self.assertEqual(aliases(name), [], name)

    def test_brackets_that_belong_to_the_chemical_name(self):
        self.assertEqual(aliases('Phenothiazin-5-ium, 3,7-bis (dimethylamino)'), [])
        self.assertEqual(aliases('Nickel bis(sulfamidate)'), [])

    def test_colour_names_and_conditional_rows(self):
        # the same colour can be permitted for other uses; its CI entry decides
        self.assertEqual(aliases('1,4,5,8-Tetraaminoanthraquinone (Disperse Blue 1)'), [])
        self.assertEqual(aliases('4-Aminophenol (p-Aminophenol) when used as a substance in hair dye products'), [])


class FilterTests(unittest.TestCase):
    def test_header_words_short_numeric_and_duplicates(self):
        self.assertEqual(aliases('Header', 'Ingredient; INCI Name; CAS No; 12345; AB; ok name; OK NAME'), ['ok name'])

    def test_inci_name_itself_is_dropped_case_insensitively(self):
        self.assertEqual(aliases('Salicylic acid', 'SALICYLIC ACID'), [])

    def test_newlines_and_condition_clauses(self):
        self.assertEqual(aliases('X', 'Broken\nname'), [])
        self.assertEqual(aliases('Butane, if it contains = >0,1 % w/w Butadiene'), [])

    def test_cap_counts_dropped(self):
        result, dropped = build_aliases('Cap', [('; '.join(f'Name {i}' for i in range(30)), False)])
        self.assertEqual(len(result), ALIAS_CAP)
        self.assertEqual(dropped, 30 - ALIAS_CAP)

    def test_record_without_aliases_has_no_key(self):
        record = map_to_frontend_format({'ingredient_name': 'Plain name'}, 'prohibited', 'JP')
        self.assertNotIn('Aliases', record)
        record = map_to_frontend_format({'ingredient_name': 'Mercury and its compounds'}, 'prohibited', 'JP')
        self.assertEqual(record['Aliases'], ['Mercury'])


class RealDataTests(unittest.TestCase):
    """与前端测试相同的三条真实数据断言，直接对提取结果验证"""

    def load(self, jurisdiction):
        path = REPO_ROOT / 'data' / 'extracted' / jurisdiction / 'extracted_latest.json'
        if not path.exists():
            self.skipTest(f'{path} missing')
        return json.loads(path.read_text(encoding='utf-8'))

    def find(self, rows, jurisdiction, predicate):
        for row in rows:
            record = map_to_frontend_format(row, 'x', jurisdiction)
            if predicate(record):
                return record
        self.fail('row not found')

    def test_cn_phenoxyethanol(self):
        data = self.load('CN')
        tables = data['tables']
        rows = tables.get('preservatives', {}).get('ingredients') or tables['prohibited']['ingredients']
        record = self.find(rows, 'CN', lambda r: r['INCI_Name'] == '2-Phenoxyethanol')
        self.assertIn('Phenoxyethanol', record['Aliases'])

    def test_cn_hydroquinone(self):
        rows = self.load('CN')['tables']['prohibited']['ingredients']
        record = self.find(rows, 'CN', lambda r: r['INCI_Name'] == '1,4-Dihydroxybenzene (Hydroquinone)')
        self.assertIn('Hydroquinone', record['Aliases'])

    def test_eu_sodium_benzoate(self):
        rows = self.load('EU')['annexes']['preservatives']['ingredients']
        record = self.find(rows, 'EU', lambda r: r['INCI_Name'] == 'BENZOIC ACID; SODIUM BENZOATE')
        self.assertEqual(record['Aliases'][:2], ['BENZOIC ACID', 'SODIUM BENZOATE'])

    def test_asean_isopropylparaben(self):
        rows = self.load('ASEAN')['tables']['prohibited']['ingredients']
        record = self.find(rows, 'ASEAN', lambda r: 'Isopropylparaben' in r.get('Aliases', []))
        self.assertTrue(record['INCI_Name'].startswith('Isopropyl 4-hydroxybenzoate'))

    def test_alias_sources_per_jurisdiction(self):
        self.assertEqual(alias_sources({'ingredient_name': 'X'}, 'JP'), [])
        self.assertEqual(alias_sources({'synonyms': 'A; B'}, 'CA'), [('A; B', False)])
        self.assertEqual(alias_sources({'Synonyms': ['A', 3], 'ingredient_name': 'N'}, 'ASEAN'),
                         [('A', False), ('N', False)])


if __name__ == '__main__':
    unittest.main()
