"""
Limit-cell parsing shared by the extractors (BasePDFExtractor.case_limits /
limit_fields / floor_to_zero): one percentage per product-type case, ceiling
and floor, and the zero floor for product types in which a substance is not
permitted. Cells are quoted from the official annexes.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extractors.base_extractor import BasePDFExtractor  # noqa: E402


class Extractor(BasePDFExtractor):
    """Concrete stand-in: the helpers under test do not touch a PDF."""

    def __init__(self):
        pass

    def extract(self):  # pragma: no cover - abstract method stub
        return {}


@pytest.fixture
def extractor():
    return Extractor()


@pytest.mark.parametrize(
    "cell, expected",
    [
        # one limit per lettered case
        ("(a) 3.0% (b) 2.0% (c) 0.5%", [3.0, 2.0, 0.5]),
        ("a) 2.5% (acid) b) 1.7% (acid) c) 0.5% (acid)", [2.5, 1.7, 0.5]),
        ("a) 6% b) 2,2% c) 0,5% Footnote 1: ...", [6.0, 2.2, 0.5]),
        # nested roman / numbered sub-cases are cases too
        ("(a) (i) 8% (ii) 11% (b) 5% (c) 2% (d) 11%", [8.0, 11.0, 5.0, 2.0, 11.0]),
        ("(a) 1. 2% (6) 2. 4.5% (6)", [2.0, 4.5]),
        # a restatement on another basis inside one case is not a second case
        ("(b) 0.68% as free base (1.0% as dihydrochloride)", [0.68]),
        ("(a) 12 % of H2O2 (40 volumes), present or released (b) 4 % of H2O2", [12.0, 4.0]),
        # no case markers: a single limit, even when restated on another basis
        ("20% (as anhydrous aluminium zirconium chloride hydroxide) 5.4% (as zirconium)", [20.0]),
        ("0,2% corresponding to 0,0024% of silver", [0.2]),
        # mixture totals do not raise the ceiling of a single substance
        ("- 0,14% (as acid) for the sum of the individual concentrations - 0,8% (as acid) for mixtures", [0.14]),
        ("0,4% (as acid) for single ester 0,8% (as acid) for mixtures of esters", [0.4]),
        # product-type words start a case
        ("Rinse-off products; 0.2% (as phenol) Leave-on products; 0.15% (as phenol)", [0.2, 0.15]),
        ("(a) 25 %; (b) 1,4 % for general consumers, and 1.1 % for professional use.", [25.0, 1.4, 1.1]),
        ("氧化型染发产品: 1.0%; 非氧化型染发产品: 1.2%", [1.0, 1.2]),
        ("(a) 总量5%（以硼酸计）(b) 总量3%（以硼酸计）", [5.0, 3.0]),
        # 'd)' inside '(as acid)' is not a marker
        ("1.5% (as acid)", [1.5]),
        # bare lists: the case labels sit in another column, every value is a case
        ("0.035% 3.5%", [0.035, 3.5]),
        ("0.1% 0.5% 0.6%", [0.1, 0.5, 0.6]),
        ("1.5%\n0.1%", [1.5, 0.1]),
        ("0.2% total retinol equivalents 1.0% total retinol equivalents", [0.2, 1.0]),
        ("45% Persulphate before mixing with hydrogen peroxide. Not to exceed 20% after mixing.", [45.0, 20.0]),
        ("总量 20%（以无水氯化羟锆铝计）总量5.4%（以锆计）", [20.0]),
        # tiered ranges: a case's limit is the upper bound of its range
        ("(i) ≤ 10% total (ii) > 10% - 20% total (iii) > 20%-30% total", [10.0, 20.0, 30.0]),
        ("(e) (i) 0.1% H2O2 (ii) >0.1 to < 6% H2O2 (iii) >6% to 35% H2O2", [0.1, 6.0, 35.0]),
        ("between 3% and 18%", [18.0]),
        ("", []),
        ("Not more than needed", []),
    ],
)
def test_case_limits(extractor, cell, expected):
    assert extractor.case_limits(cell) == expected


def test_limit_fields_ceiling_and_floor(extractor):
    assert extractor.limit_fields("(a) 3.0% (b) 2.0% (c) 0.5%") == {"max_conc_percent": 3.0, "min_conc_percent": 0.5}
    assert extractor.limit_fields("1.0%") == {"max_conc_percent": 1.0}
    # alternative bases collapse to one limit: no floor
    assert extractor.limit_fields("20% (as anhydrous ...) 5.4% (as zirconium)") == {"max_conc_percent": 20.0}
    assert extractor.limit_fields("see conditions") == {"max_conc_percent": None}


def test_limit_fields_strict_excludes_impurity_limits(extractor):
    assert extractor.limit_fields("0.1% w/w of 1,3-butadiene", strict=True) == {"max_conc_percent": None}
    assert extractor.limit_fields("between 3% and 18%", strict=True) == {"max_conc_percent": None}
    assert extractor.limit_fields("a) 0.1% b) 3%", strict=True) == {"max_conc_percent": 3.0, "min_conc_percent": 0.1}


def test_floor_to_zero_for_not_permitted_product_types(extractor):
    fields = extractor.limit_fields("b) 0.2% c) 0.3%", strict=True)
    conditions = "a) Not permitted in products applied to mucous membranes. b) Leave-on c) Rinse-off"
    assert extractor.floor_to_zero(fields, conditions) == {"max_conc_percent": 0.3, "min_conc_percent": 0.0}
    # without a prohibited case the floor stays
    assert extractor.floor_to_zero(extractor.limit_fields("a) 0.1% b) 3%"), "a) As a preservative b) Rinse-off") == {
        "max_conc_percent": 3.0, "min_conc_percent": 0.1}
    # nothing to do without a ceiling
    assert extractor.floor_to_zero({"max_conc_percent": None}, "Not permitted in aerosols") == {"max_conc_percent": None}
