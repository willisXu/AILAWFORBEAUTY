"""
将extracted PDF数据转换成parsed格式（前端兼容版本）

这个脚本将data/extracted/目录下的PDF提取数据转换成
data/parsed/目录下的前端兼容格式。

前端期望的字段格式：
- INCI_Name: 成分的国际通用名（必须）
- CAS_No: CAS编号
- CN_Name: 中文名
- Status: 状态（PROHIBITED/RESTRICTED/ALLOWED/LISTED）（必须）
- Table_Type: 表格类型
- Max_Conc_Percent: 最大浓度百分比上限（可选；限量栏列出多种产品类型时为最宽松值）
- Min_Conc_Percent: 多种产品类型中最严格的限量（可选；仅在与 Max_Conc_Percent 不同时写出）
- Product_Type: 产品类型（可选）
- Conditions: 条件/限制（可选）
- Aliases: 别名数组（可选；官方表格同一单元格里的其他名称、CN 的 INCI名称栏、ASEAN/CA 的 synonyms，
  前端按名称索引，使名称匹配不再只看 INCI_Name；没有别名的记录不带此键）

用法（在仓库根目录执行）：
    python scripts/convert_extracted_to_parsed.py [--jurisdictions CN EU] [--sync]

--sync 会把 data/parsed/<J>/v2/*_latest.json 复制到前端读取的位置：
    data/parsed/<J>/*_latest.json 与 app/public/data/parsed/<J>/*_latest.json
并把 data/rules/<J>/latest.json 镜射到 app/public/data/rules/<J>/latest.json。
"""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent))

from extractors.cn_extractor import split_merged_tables

ALL_JURISDICTIONS = ['CN', 'EU', 'JP', 'CA', 'ASEAN']

STATUS_MAPPING = {
    'prohibited': 'PROHIBITED',
    'restricted': 'RESTRICTED',
    'preservatives': 'ALLOWED',
    'uv_filters': 'ALLOWED',
    'colorants': 'ALLOWED',
    'whitelist': 'LISTED',
}

# 表类型映射
TABLE_MAPPING = {
    # EU
    "Annex II - Prohibited Substances": "prohibited",
    "Annex III - Restricted Substances": "restricted",
    "Annex IV - Colorants": "colorants",
    "Annex V - Preservatives": "preservatives",
    "Annex VI - UV Filters": "uv_filters",
    # JP
    "ネガティブリスト (Negative List)": "prohibited",
    "Appendix 1 - Negative List": "prohibited",
    "Appendix 2 - Restricted Ingredients": "restricted",
    "ポジティブリスト (Positive List)": "preservatives",  # 包含多种
    # CA
    "Prohibited Ingredients": "prohibited",
    "Restricted Ingredients": "restricted",
    # CN
    "prohibited": "prohibited",
    "restricted": "restricted",
    "preservatives": "preservatives",
    "uv_filters": "uv_filters",
    "colorants": "colorants",
    # 准用染发剂只允许在染发产品中限量使用，归入限用表
    "hair_dyes": "restricted",
}


# ---------------------------------------------------------------------------
# Aliases：官方表格常把多个名称写在同一单元格（"BENZOIC ACID; SODIUM BENZOATE"、
# "Clofenotane (INN); DDT (ISO)"、"BUTYLPARABEN/PROPYLPARABEN/..."），CN 另有 INCI名称栏
# （INCI_Name 为 "2-Phenoxyethanol" 而 INCI名称为 "Phenoxyethanol"），ASEAN/CA 带 synonyms；
# 而很多行没有 CAS 号，只按 INCI_Name 匹配会漏掉它们。这里把这些名称整理成 Aliases 数组，
# 前端把每个别名加入名称索引，别名匹配与 INCI_Name 匹配完全等价。
#
# 规则（按来源字符串逐条处理）：
#   硬分隔符  ';'，以及至少一侧带空格的 '/'（"CI 42053/ FAST GREEN FCF"）；全大写字符串中的裸 '/'
#            （"BUTYLPARABEN/PROPYLPARABEN"，INCI 词汇表写法）。拆开后整串不保留（整串不是名称）。
#            混合大小写的裸 '/' 不拆："Cannabis Sativa Flower/Leaf/Stem Extract"、"Directive 96/29/Euratom"。
#   软分隔符  ','、' and '、': '，只用于 CN 的 INCI名称栏（soft_split=True），整串同时保留，因为整串本身
#            可能就是收录名（"Benzalkonium chloride, bromide and saccharinate"）。位点逗号（"...-1, 3-diol"）
#            不算分隔符；含 its/their/mixture/with/except 的描述性短语不拆；拆出的碎片若以 '-' 结尾
#            （CAS 倒置名 "Benzoic acid, 2-hydroxy-"）则整体放弃拆分；裸盐/阴离子词（"bromide"）丢弃。
#            ASEAN/CA 的 synonyms 里 CAS 倒置名很常见（"Benzene, methyl-"），所以它们不做软拆分。
#   命名标记  (INN) (ISO) (INNM) (USAN) (BAN) (JAN) [INCI] 以及 "(CAS No. ...)" 去掉，只保留去掉标记后的
#            名称：成分表从不带这些标记，而匹配是精确（规范化后）比较，带标记的变体不会多匹配到任何输入。
#   nano     "(nano)" 不去掉——它是独立的法规条目——另外生成标签写法 "[nano]"（Regulation 1223/2009
#            第 19(1)(g) 条要求纳米成分在成分表中以 [nano] 标示）。纳米条目不接受不含 nano 的别名，
#            否则 "Hydroxyapatite (nano)" 的化学名 "Hydroxyapatite" 会把纳米限制套到普通形态上。
#   变体     "X and its/their ..." 额外给出 X；"X (IPBC)" 额外给出 X 与 IPBC；"CI 12345" 额外给出 "CI12345"；
#            位点逗号后的空格去掉
#            （"2-Bromo-2-nitropropane-1, 3-diol" -> "...-1,3-diol"）；OCR 的 "Cl 76050" 改回 "CI 76050"；
#            色料通用名补上字母与数字间的空格（"DISPERSE YELLOW16"），"PIGMENT RED 101, 102" 展开为两个。
#   括号名   官方表常把通用名写在化学名后面的括号里："1,4-Dihydroxybenzene (Hydroquinone)"、
#            "Isobutyl 4-hydroxybenzoate (INCI: Isobutylparaben)"。成分表填的多半是括号里的名称，查不到就等于
#            漏判禁用成分，所以括号内外各给一个别名（见 _bracket_variants）。不处理的情况：括号里是部位、来源、
#            状态等说明（"Sophora flavescens Ait. (seed)" 只禁种子，不能让整株都命中）；括号是化学名的一部分
#            （"... bis (dimethylamino)"）；油与净油后面的物种名；CI 号与色料通用名（同一色料另有用途限定的条目）；
#            整条带使用条件（"when used as a substance in hair dye products"）。
#   过滤     去重（不分大小写、保持顺序）；去掉 INCI_Name 本身、短于 3 字符或长于 ALIAS_MAX_LENGTH、
#            纯数字/标点、括号不配对、表头词、含换行的条目，以及带使用条件的整句（"..., if they contain
#            > 0.1% butadiene"、"... except ..."，没有人会把它填进成分表）；首尾的脚注标记 "[1]" "(2)" 去掉；
#            每条记录最多 ALIAS_CAP 个，超出部分计数后丢弃。
#   来源     每个辖区都先处理 INCI_Name 本身（只产生去标记/[nano]/CI 变体，原样的 INCI_Name 不收），再处理
#            EU inci_name + chemical_name、CN inci_name_listed + ci_number + ci_generic_name、
#            ASEAN Synonyms + ingredient_name、CA synonyms；JP 没有别名来源。
# ---------------------------------------------------------------------------

ALIAS_CAP = 20
# 比最长的 IUPAC 名称还长的"别名"是说明段落而不是名称（CN 禁用表有整段的动物源材料描述）
ALIAS_MAX_LENGTH = 200

# 与前端 complianceChecker.ts 的 HEADER_LIKE_NAMES 一致，另加 synonyms 栏常见的占位词
HEADER_LIKE_ALIASES = {
    'ingredient', 'ingredients', 'substance', 'substances', 'inci', 'inci name', 'name',
    'chemical name', 'chemical name/inn', 'substance name', 'cas', 'cas no', 'cas number',
    'synonym', 'synonyms', 'inci名称', 'n/a', 'none', 'other', 'others', 'not applicable',
}

# 软拆分后不能单独成名的盐/阴离子/剂型碎片
SALT_FRAGMENT_WORDS = {
    'acetate', 'bromide', 'carbonate', 'chloride', 'citrate', 'derivatives', 'diacetate',
    'digluconate', 'dihydrochloride', 'ester', 'esters', 'fluoride', 'gluconate', 'hcl',
    'hydrochloride', 'hydroxide', 'iodide', 'nitrate', 'nitrite', 'oxide', 'phosphate',
    'saccharinate', 'salt', 'salts', 'sulfate', 'sulfite', 'sulphate', 'sulphite',
}

_WHITESPACE_RE = re.compile(r'\s+')
_NOMENCLATURE_TAG_RE = re.compile(
    r'\s*[\(\[]\s*(?:INN|INNM|ISO|USAN|BAN|JAN|INCI|IUPAC|9CI|8CI)(?:\s*[:/]\s*(?:INN|INNM|ISO|USAN|BAN|JAN|INCI))*\s*[\)\]]',
    re.IGNORECASE)
# 结尾的缩写 "(IPBC)" "(DEGME)"：名称本体与缩写各成一个变体
_TRAILING_ABBREVIATION_RE = re.compile(r'^(.+?)\s*\(([A-Z][A-Z0-9-]{1,7})\)$')
# 结尾括号里的通用名；括号前要有空格，"bis(sulfate)" 这类化学名片段不算
_TRAILING_BRACKET_RE = re.compile(r'^(.+?)\s+\(([^()]+)\)$')
_BRACKET_PREFIX_RE = re.compile(r'^(?:INCI\s*:\s*|=\s*)', re.IGNORECASE)
_BRACKET_SUFFIX_RE = re.compile(r'\s*-\s*(?:ISO|INN|INNM|C[Il1] \d{5})$', re.IGNORECASE)
# PDF 断行留下的 "beta- Pinene"
_HYPHEN_SPACE_RE = re.compile(r'(?<=[A-Za-z0-9])-\s+(?=[A-Za-z0-9])')
# 括号是化学名的一部分，或括号写的是油、净油的来源物种
_BRACKET_HEAD_EXCLUDED_RE = re.compile(
    r'(?:\b(?:bis|di|tri|tris|tetra|tetrakis)|-)$|\b(?:oils?|absolute|resinoid|balsam)\b', re.IGNORECASE)
# 括号里是部位、来源、状态等说明，或登记号，不是名称
_BRACKET_NOT_A_NAME_RE = re.compile(
    r'\b(?:additive|alkaloid|branched|containing|e\.?g|essential|extracts?|flowers?|for|from|fruits?|galenical|'
    r'including|isomers?|leaf|leaves|mixed|nano|notes?|of|oils?|petroleum|polymeric|powder|preparations?|principal|racemic|'
    r'roots?|seeds?|spp|stabili[sz]ed|such|used|water|with)\b|aceae$|^(?:CAS|EC|EINECS)\b', re.IGNORECASE)
_COLOUR_NAME_RE = re.compile(
    r'\bC\.?I\.?\b|\b(?:black|blue|brown|green|orange|red|violet|white|yellow)\s*(?:no\.?\s*)?\d', re.IGNORECASE)
_PLAIN_WORDS_RE = re.compile(r'^[A-Za-z][A-Za-z -]{3,}$')
_CAS_NOTE_RE = re.compile(r'\s*\(\s*CAS\s*No\.?[^)]*\)', re.IGNORECASE)
_FOOTNOTE_RE = re.compile(r'^(?:[\(\[]\d{1,2}[\)\]]\s*)+|(?:\s*[\(\[]\d{1,2}[\)\]])+$')
_NANO_TAG_RE = re.compile(r'\(\s*(nano)\s*\)', re.IGNORECASE)
_CI_NUMBER_RE = re.compile(r'^C[Il1]\.?\s*(\d{5}(?::\d)?)$', re.IGNORECASE)
_CI_SPACED_RE = re.compile(r'^CI (\d{5}(?::\d)?)$')
_AND_ITS_RE = re.compile(r'^(.{3,}?)\s+and\s+(?:its|their)\s+\S', re.IGNORECASE)
# 化学名位点逗号后的空格（"-1, 3-diol"）；色料序列（"YELLOW 42, 43"）的数字前有空格，不算
_LOCANT_COMMA_RE = re.compile(r'(?<![\s\d])(\d+),\s+(?=\d)')
# 带使用条件的整句不是任何人会填进成分表的名称
_CONDITION_CLAUSE_RE = re.compile(
    r'\b(?:if (?:it|they) contains?|except|with the exception|when used|other than|not more than)\b', re.IGNORECASE)
_HARD_SPLIT_RE = re.compile(r';|\s+/\s*|\s*/\s+')
_SOFT_SPLIT_RE = re.compile(r',|;|:\s+|\s+and\s+', re.IGNORECASE)
_NO_SOFT_SPLIT_RE = re.compile(r'\b(?:its|their|mixture|with|except|including)\b', re.IGNORECASE)
_NUMERIC_ONLY_RE = re.compile(r'^[\d\s.,:;/()\[\]-]*$')
_LETTER_DIGIT_RE = re.compile(r'(?<=[A-Za-z])(?=\d)')
_COLOUR_INDEX_LIST_RE = re.compile(r'^(.*[A-Za-z])\s+(\d+(?:\s*,\s*\d+)+)$')


def _normalize_space(text: str) -> str:
    return _WHITESPACE_RE.sub(' ', str(text)).strip()


def _balanced(text: str) -> bool:
    return text.count('(') == text.count(')') and text.count('[') == text.count(']')


def _strip_notes(text: str) -> str:
    """去掉 "(CAS No. ...)" 与命名体系标记；在拆分之前做，免得标记里的 ' / ' 被当成分隔符"""
    text = _CAS_NOTE_RE.sub(' ', _normalize_space(text))
    text = _NOMENCLATURE_TAG_RE.sub(' ', text)
    text = re.sub(r'\s+([,;:)\]])', r'\1', text)
    text = re.sub(r'([(\[])\s+', r'\1', text)
    return _normalize_space(text)


def _hard_parts(text: str) -> List[str]:
    """按硬分隔符拆分：';'、至少一侧带空格的 '/'，全大写字符串还按裸 '/' 拆；括号内不拆"""
    bare_slash = not re.search(r'[a-z]', text)
    parts: List[str] = []
    current: List[str] = []
    depth = 0
    for i, ch in enumerate(text):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        if depth == 0:
            if ch == ';':
                parts.append(''.join(current))
                current = []
                continue
            if ch == '/':
                spaced = (i > 0 and text[i - 1].isspace()) or (i + 1 < len(text) and text[i + 1].isspace())
                if spaced or bare_slash:
                    parts.append(''.join(current))
                    current = []
                    continue
        current.append(ch)
    parts.append(''.join(current))
    return [part for part in (p.strip() for p in parts) if part]


def _soft_parts(text: str) -> List[str]:
    """CN INCI名称栏的 ',' / ' and ' / ': ' 拆分；只在每一段都明显是独立名称时拆"""
    if _NO_SOFT_SPLIT_RE.search(text):
        return []
    protected = re.sub(r'(?<=\d),(\s*)(?=\d)', '\x00\\1', text)
    parts = [p.replace('\x00', ',').strip() for p in _SOFT_SPLIT_RE.split(protected)]
    if len(parts) < 2:
        return []
    # 任一段太短（"N,N-bis(...)" 的 "N"）、不以字母数字开头或以 '-' 结尾（CAS 倒置名）就整体放弃
    if any(len(p) < 3 or not p[0].isalnum() or p.endswith('-') or not re.search(r'[A-Za-z]', p) for p in parts):
        return []
    return [p for p in parts if p.lower() not in SALT_FRAGMENT_WORDS]


def _clean_alias(text: str) -> str:
    text = _strip_notes(text)
    text = _FOOTNOTE_RE.sub('', text)
    text = text.strip(' ,;')
    # 整个名称被一对括号包住："(p-Cresidine)"
    if len(text) > 2 and text[0] == '(' and text[-1] == ')' and _balanced(text[1:-1]):
        text = text[1:-1].strip()
    match = _CI_NUMBER_RE.match(text)
    if match:
        text = f'CI {match.group(1)}'
    return _normalize_space(text)


def _bracket_names(text: str) -> List[str]:
    """结尾括号里的名称；'(amydricaine, alypine)' 这种纯单词列表才按逗号拆，位点逗号不拆"""
    names: List[str] = []
    for part in text.split(';'):
        pieces = [p.strip() for p in part.split(',')]
        if len(pieces) < 2 or not all(_PLAIN_WORDS_RE.match(p) for p in pieces):
            pieces = [part.strip()]
        for piece in pieces:
            piece = _BRACKET_SUFFIX_RE.sub('', _BRACKET_PREFIX_RE.sub('', piece)).strip(' ,"“”')
            piece = _HYPHEN_SPACE_RE.sub('-', piece)
            if len(re.findall(r'[^\W\d_]', piece)) < 4 or piece.lower() in SALT_FRAGMENT_WORDS:
                continue
            if _BRACKET_NOT_A_NAME_RE.search(piece) or _COLOUR_NAME_RE.search(piece):
                continue
            names.append(piece)
    return names


def _bracket_variants(name: str) -> List[str]:
    """'1,4-Dihydroxybenzene (Hydroquinone)' -> 括号外与括号内的名称；括号里不是名称时不产生任何变体"""
    match = _TRAILING_BRACKET_RE.match(name)
    if not match:
        return []
    head = match.group(1).strip(' ,;')
    if not _balanced(head) or _BRACKET_HEAD_EXCLUDED_RE.search(head):
        return []
    names = _bracket_names(match.group(2))
    if not names:
        return []
    variants = [] if _BRACKET_NOT_A_NAME_RE.search(head) or _COLOUR_NAME_RE.search(head) else [head]
    for inner in names:
        variants.append(inner)
        and_its = _AND_ITS_RE.match(inner)
        if and_its:
            variants.append(and_its.group(1).strip(' ,;'))
    return variants


def _alias_variants(name: str) -> List[str]:
    variants = [name]
    match = _AND_ITS_RE.match(name)
    if match:
        head = match.group(1).strip(' ,;')
        if _balanced(head):
            variants.append(head)
    if not _CONDITION_CLAUSE_RE.search(name):
        for candidate in list(variants):
            variants.extend(_bracket_variants(candidate))
    match = _TRAILING_ABBREVIATION_RE.match(name)
    if match and match.group(2).lower() != 'nano' and _balanced(match.group(1)):
        variants.extend([match.group(1).strip(' ,;'), match.group(2)])
    if _NANO_TAG_RE.search(name):
        variants.append(_NANO_TAG_RE.sub(r'[\1]', name))
    match = _CI_SPACED_RE.match(name)
    if match:
        variants.append(f'CI{match.group(1)}')
    unspaced = _LOCANT_COMMA_RE.sub(r'\1,', name)
    if unspaced != name:
        variants.append(unspaced)
    return variants


def _colour_index_names(text: str) -> List[str]:
    """CN 色料通用名："DISPERSE YELLOW16" -> "DISPERSE YELLOW 16"；"PIGMENT RED 101, 102" 展开"""
    text = _LETTER_DIGIT_RE.sub(' ', _normalize_space(text))
    match = _COLOUR_INDEX_LIST_RE.match(text)
    if match:
        return [text] + [f'{match.group(1)} {n.strip()}' for n in match.group(2).split(',')]
    return [text]


def build_aliases(inci_name: str, sources: List[Any], cap: int = ALIAS_CAP) -> Tuple[List[str], int]:
    """
    从来源字符串整理别名

    Args:
        inci_name: 记录的 INCI_Name（本身不作为别名）
        sources: (text, soft_split) 元组；soft_split=True 时还按 ',' / ' and ' / ': ' 拆分

    Returns:
        (aliases, 因上限丢弃的条数)
    """
    inci_key = _normalize_space(inci_name).lower()
    nano_record = bool(_NANO_TAG_RE.search(inci_name)) or '[nano]' in inci_key
    seen = {inci_key}
    aliases: List[str] = []

    def add(candidate: str) -> None:
        for variant in _alias_variants(candidate):
            variant = _normalize_space(variant)
            key = variant.lower()
            if len(variant) < 3 or len(variant) > ALIAS_MAX_LENGTH or key in seen:
                continue
            if key in HEADER_LIKE_ALIASES or key in SALT_FRAGMENT_WORDS:
                continue
            if _NUMERIC_ONLY_RE.match(variant) or not _balanced(variant) or _CONDITION_CLAUSE_RE.search(variant):
                continue
            if nano_record and 'nano' not in key:
                continue
            seen.add(key)
            aliases.append(variant)

    for text, soft_split in [(inci_name, False)] + list(sources):
        if not isinstance(text, str) or not text.strip():
            continue
        if '\n' in text:
            # 含换行的单元格是 PDF 换行残片，不可靠
            continue
        for part in _hard_parts(_strip_notes(text)):
            cleaned = _clean_alias(part)
            if not cleaned:
                continue
            add(cleaned)
            if soft_split:
                for piece in _soft_parts(cleaned):
                    add(_clean_alias(piece))

    dropped = max(0, len(aliases) - cap)
    return aliases[:cap], dropped


def alias_sources(ingredient: Dict[str, Any], jurisdiction: str) -> List[Tuple[str, bool]]:
    """各辖区提取结果中可作为别名来源的字段"""
    sources: List[Tuple[str, bool]] = []
    if jurisdiction == 'EU':
        sources.append((ingredient.get('inci_name') or '', False))
        sources.append((ingredient.get('chemical_name') or '', False))
    elif jurisdiction == 'CN':
        sources.append((ingredient.get('inci_name_listed') or '', True))
        sources.append((ingredient.get('ci_number') or '', False))
        for name in _colour_index_names(ingredient.get('ci_generic_name') or ''):
            sources.append((name, False))
    elif jurisdiction == 'ASEAN':
        synonyms = ingredient.get('Synonyms') or ingredient.get('synonyms') or []
        if isinstance(synonyms, str):
            synonyms = [synonyms]
        sources.extend((s, False) for s in synonyms if isinstance(s, str))
        sources.append((ingredient.get('ingredient_name') or '', False))
    elif jurisdiction == 'CA':
        synonyms = ingredient.get('synonyms') or ''
        if isinstance(synonyms, list):
            synonyms = '; '.join(s for s in synonyms if isinstance(s, str))
        sources.append((synonyms, False))
    return sources


def map_to_frontend_format(ingredient: Dict[str, Any], table_type: str, jurisdiction: str,
                           alias_stats: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """
    将extracted数据格式映射到前端期望的格式

    Args:
        ingredient: 原始成分数据
        table_type: 表格类型 (prohibited, restricted, etc.)
        jurisdiction: 管辖区代码
        alias_stats: 可选；累计 records_with_aliases / aliases / dropped_by_cap

    Returns:
        前端兼容格式的记录
    """
    # 提取INCI名称（英文名称）
    inci_name = (
        ingredient.get('INCI_Name') or
        ingredient.get('inci_name') or  # EU格式：Name of Common Ingredients Glossary（无则已回退为化学名）
        ingredient.get('ingredient_name_en') or  # CN格式：英文名称（INCI名称栏另存于 Conditions）
        ingredient.get('chemical_name') or  # EU旧格式
        ingredient.get('ingredient_name') or  # JP/CA格式
        ''
    )
    inci_name = re.sub(r'\s+', ' ', str(inci_name)).strip()

    # 提取CAS号
    cas_no = ingredient.get('cas_no') or ingredient.get('CAS_No') or ingredient.get('CAS_NO') or ''

    # 提取中文名称
    cn_name = (
        ingredient.get('ingredient_name_cn') or  # CN格式
        ingredient.get('CN_Name') or
        ''
    )

    # 提取限制条件/最大浓度
    restrictions = ingredient.get('restrictions') or ingredient.get('restriction') or ''
    max_amount = ingredient.get('max_amount') or ingredient.get('Max_Conc_Percent') or ''
    conditions = ingredient.get('conditions') or ingredient.get('Conditions') or restrictions or ''

    # 最大浓度：提取器已按各辖区规则解析出数值时直接采用（可能为 None，表示无数值上限）
    # max_conc_percent 为上限（所有产品类型都不得超过）；若限量栏列出多种产品类型，
    # min_conc_percent 为其中最严格的值，两者之间的浓度由前端判为 insufficient_info（需人工核对）
    max_conc_percent = None
    min_conc_percent = None
    if 'max_conc_percent' in ingredient:
        value = ingredient.get('max_conc_percent')
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            max_conc_percent = float(value)
        floor = ingredient.get('min_conc_percent')
        if isinstance(floor, (int, float)) and not isinstance(floor, bool):
            min_conc_percent = float(floor)
    elif max_amount:
        # 旧格式：尝试从字符串中提取数字（例如 "0.5 g" -> 0.5）
        match = re.search(r'([\d.]+)', str(max_amount))
        if match:
            try:
                max_conc_percent = float(match.group(1))
            except ValueError:
                pass

    # 构建前端兼容格式
    mapped_record = {
        'INCI_Name': inci_name,
        'CAS_No': cas_no,
        'CN_Name': cn_name,
        'Status': STATUS_MAPPING.get(table_type, 'NOT_SPECIFIED'),
        'Table_Type': table_type,
    }

    # 添加可选字段
    if max_conc_percent is not None:
        mapped_record['Max_Conc_Percent'] = max_conc_percent
        if min_conc_percent is not None and min_conc_percent < max_conc_percent:
            mapped_record['Min_Conc_Percent'] = min_conc_percent

    if conditions:
        mapped_record['Conditions'] = conditions

    legal_basis = ingredient.get('source_table') or ingredient.get('annex')
    if legal_basis:
        mapped_record['Legal_Basis'] = legal_basis

    # 别名（见 build_aliases 的规则说明）；没有别名的记录不带此键
    aliases, dropped_by_cap = build_aliases(inci_name, alias_sources(ingredient, jurisdiction))
    if aliases:
        mapped_record['Aliases'] = aliases
    if alias_stats is not None:
        alias_stats['records_with_aliases'] += 1 if aliases else 0
        alias_stats['aliases'] += len(aliases)
        alias_stats['dropped_by_cap'] += dropped_by_cap

    # 添加原始数据作为参考（调试用）
    mapped_record['_original'] = {
        'reference_number': ingredient.get('reference_number') or ingredient.get('serial_number'),
        'jurisdiction': jurisdiction
    }

    return mapped_record


def write_table(parsed_dir: Path, jurisdiction: str, table_type: str, records: List[Dict[str, Any]],
                version: str, generated_at: str) -> Path:
    parsed_data = {
        "jurisdiction": jurisdiction,
        "table_type": table_type,
        "version": version,
        "generated_at": generated_at,
        "total_records": len(records),
        "records": records
    }
    output_file = parsed_dir / f"{table_type}_latest.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_data, f, ensure_ascii=False, indent=2)
    return output_file


def convert_jurisdiction(jurisdiction: str, extracted_file: Path) -> Dict[str, int]:
    """
    转换单个管辖区的数据

    Args:
        jurisdiction: 管辖区代码
        extracted_file: extracted数据文件路径

    Returns:
        转换统计信息
    """
    print(f"\n{'='*80}")
    print(f"转换 {jurisdiction} 数据")
    print(f"{'='*80}")

    # 加载extracted数据
    with open(extracted_file, 'r', encoding='utf-8') as f:
        extracted_data = json.load(f)

    # 输出目录
    parsed_dir = Path(f"data/parsed/{jurisdiction}/v2")
    parsed_dir.mkdir(parents=True, exist_ok=True)

    generated_at = datetime.now(timezone.utc).isoformat()
    version = datetime.now().strftime("%Y%m%d")

    # 每种表类型可能来自多个来源表（例如 CN 的限用组分 + 准用染发剂），先汇总再写出
    records_by_type: Dict[str, List[Dict[str, Any]]] = {}
    alias_stats_by_type: Dict[str, Dict[str, int]] = {}

    def alias_stats_for(table_type: str) -> Dict[str, int]:
        return alias_stats_by_type.setdefault(
            table_type, {'records_with_aliases': 0, 'aliases': 0, 'dropped_by_cap': 0})

    if 'tables' in extracted_data:
        # CN格式
        tables = extracted_data['tables']
        if jurisdiction == 'CN':
            # 旧的提取结果可能把所有表都放在 prohibited 里
            tables = split_merged_tables(tables)
            if (tables.get('prohibited') or {}).get('extraction_status') == 'merged_tables_unsplit':
                raise ValueError(
                    "CN prohibited list still contains every STSC table (merged_tables_unsplit); "
                    "refusing to write it as prohibited_latest.json. Fix MERGED_TABLE_ORDER or the extraction first."
                )

        for table_name, table_data in tables.items():
            if not isinstance(table_data, dict):
                continue

            ingredients = table_data.get('ingredients', [])
            if not ingredients:
                continue

            table_type = TABLE_MAPPING.get(table_name, table_name)
            stats = alias_stats_for(table_type)
            mapped = [map_to_frontend_format(ing, table_type, jurisdiction, stats) for ing in ingredients]
            records_by_type.setdefault(table_type, []).extend(mapped)
            print(f"  {table_name} -> {table_type}: {len(mapped)} 条记录")

    elif 'categories' in extracted_data or 'annexes' in extracted_data:
        # EU/JP/CA格式
        data_source = extracted_data.get('categories') or extracted_data.get('annexes', {})
        for cat_name, cat_data in data_source.items():
            if not isinstance(cat_data, dict):
                continue

            ingredients = cat_data.get('ingredients', [])
            if not ingredients:
                continue

            # 查找表类型映射
            table_name = cat_data.get('name', cat_name)
            table_type = TABLE_MAPPING.get(table_name, cat_name)

            # JP的positive_list可能包含多种类型，暂时归类为preservatives
            if cat_name == 'positive_list':
                table_type = 'preservatives'

            stats = alias_stats_for(table_type)
            mapped = [map_to_frontend_format(ing, table_type, jurisdiction, stats) for ing in ingredients]
            records_by_type.setdefault(table_type, []).extend(mapped)
            print(f"  {cat_name} -> {table_type}: {len(mapped)} 条记录")

    stats = {}
    for table_type, records in records_by_type.items():
        output_file = write_table(parsed_dir, jurisdiction, table_type, records, version, generated_at)
        stats[table_type] = len(records)
        alias_stats = alias_stats_by_type.get(table_type, {})
        print(f"✓ {table_type}: {len(records)} 条记录 -> {output_file}")
        print(f"    Aliases: {alias_stats.get('records_with_aliases', 0)} 条记录带别名，"
              f"共 {alias_stats.get('aliases', 0)} 个，超出上限 {ALIAS_CAP} 而丢弃 {alias_stats.get('dropped_by_cap', 0)} 个")

    return stats


def sync_frontend_copies(jurisdiction: str) -> None:
    """把 v2 的 *_latest.json 与 data/rules 的 latest.json 复制到前端读取的位置"""
    source_dir = Path(f"data/parsed/{jurisdiction}/v2")
    for target_dir in (Path(f"data/parsed/{jurisdiction}"), Path(f"app/public/data/parsed/{jurisdiction}")):
        target_dir.mkdir(parents=True, exist_ok=True)
        for source in sorted(source_dir.glob("*_latest.json")):
            shutil.copyfile(source, target_dir / source.name)
            print(f"  同步 {source} -> {target_dir / source.name}")

    rules_latest = Path(f"data/rules/{jurisdiction}/latest.json")
    if rules_latest.exists():
        mirror_dir = Path(f"app/public/data/rules/{jurisdiction}")
        mirror_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rules_latest, mirror_dir / rules_latest.name)
        print(f"  同步 {rules_latest} -> {mirror_dir / rules_latest.name}")


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="PDF Extracted数据 -> Parsed数据转换工具")
    parser.add_argument('--jurisdictions', nargs='+', choices=ALL_JURISDICTIONS, default=ALL_JURISDICTIONS,
                        help='要转换的管辖区（默认全部）')
    parser.add_argument('--sync', action='store_true',
                        help='同步 v2 结果到 data/parsed/<J>/ 与 app/public/data/parsed/<J>/，并镜射 data/rules')
    args = parser.parse_args()

    print("="*80)
    print("PDF Extracted数据 -> Parsed数据转换工具")
    print("="*80)

    total_stats = {}
    failed = []

    for jurisdiction in args.jurisdictions:
        extracted_file = Path(f"data/extracted/{jurisdiction}/extracted_latest.json")

        if not extracted_file.exists():
            print(f"\n⚠️  {jurisdiction}: 未找到extracted数据文件")
            continue

        try:
            stats = convert_jurisdiction(jurisdiction, extracted_file)
            total_stats[jurisdiction] = stats
            if args.sync:
                sync_frontend_copies(jurisdiction)
        except Exception as e:
            failed.append(jurisdiction)
            print(f"\n❌ {jurisdiction}: 转换失败 - {e}")
            import traceback
            traceback.print_exc()

    # 打印总结
    print("\n" + "="*80)
    print("转换总结")
    print("="*80)

    grand_total = 0
    for jurisdiction, stats in total_stats.items():
        j_total = sum(stats.values())
        grand_total += j_total
        print(f"\n{jurisdiction}: {j_total} 条记录")
        for table_type, count in stats.items():
            print(f"  - {table_type}: {count} 条")

    print(f"\n总计: {grand_total} 条记录")
    print("="*80)

    if failed:
        print(f"\n❌ 转换失败的管辖区: {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
