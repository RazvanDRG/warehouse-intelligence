"""T-009 AC-7: a product goes to a zone category by a keyword in its SKU or name; unmatched goes to Ambient (D-044)."""

import pytest

from adapters.warehouse.twin.mapping import DEFAULT_CATEGORY, CategoryRule, category_for

RULES = [
    CategoryRule(keyword="milk", category="dairy_chilled"),
    CategoryRule(keyword="yogurt", category="dairy_chilled"),
    CategoryRule(keyword="water", category="beverages_heavy"),
    CategoryRule(keyword="bev-", category="beverages_heavy"),
    CategoryRule(keyword="apple", category="fresh"),
    CategoryRule(keyword="soap", category="household"),
]


def test_default_is_ambient():
    assert DEFAULT_CATEGORY == "ambient"


@pytest.mark.parametrize(
    ("sku", "name", "category"),
    [
        ("DRY-001", "Whole milk 1L", "dairy_chilled"),
        ("DRY-002", "Greek YOGURT", "dairy_chilled"),
        ("BEV-010", "Orange juice", "beverages_heavy"),
        ("X-1", "Mineral water 6x2L", "beverages_heavy"),
        ("FR-7", "Apples red", "fresh"),
    ],
)
def test_a_keyword_in_the_sku_or_name_gives_the_category(sku, name, category):
    assert category_for(sku, name, RULES) == category


def test_unmatched_product_goes_to_ambient():
    assert category_for("PASTA-500", "Spaghetti 500g", RULES) == "ambient"


def test_no_rules_means_ambient():
    assert category_for("DRY-001", "Whole milk", []) == "ambient"


def test_higher_priority_wins():
    rules = [
        CategoryRule(keyword="milk", category="dairy_chilled"),
        CategoryRule(keyword="soap", category="household", priority=10),
    ]
    assert category_for("HH-1", "Milk soap", rules) == "household"


def test_on_equal_priority_the_longest_keyword_wins():
    rules = [
        CategoryRule(keyword="milk", category="dairy_chilled"),
        CategoryRule(keyword="milk chocolate", category="ambient_sweets"),
    ]
    assert category_for("SW-1", "Milk chocolate bar", rules) == "ambient_sweets"


def test_the_same_answer_whatever_the_sequence_of_rules():
    rules = [
        CategoryRule(keyword="soap", category="household"),
        CategoryRule(keyword="milk", category="dairy_chilled"),
    ]
    product = ("HH-2", "Soap with milk")
    # Equal priority and equal length: the keyword that sorts first ("milk") decides, so the answer never
    # depends on the sequence the rows come back from the database.
    assert category_for(*product, rules) == category_for(*product, list(reversed(rules))) == "dairy_chilled"


def test_empty_sku_or_name_is_fine():
    assert category_for("", "", RULES) == "ambient"
