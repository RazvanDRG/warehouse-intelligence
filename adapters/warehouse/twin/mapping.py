"""Which zone category a product belongs in, from the category_rules table (D-044).

System 1 products have no category, so this mapping is simulated and declared as such in the README.
A rule matches when its keyword appears in the product's SKU or name, ignoring case. The highest priority wins,
then the longest keyword, then the keyword that sorts first, so the answer never depends on the row sequence.
"""

from collections.abc import Iterable
from dataclasses import dataclass

DEFAULT_CATEGORY = "ambient"


@dataclass(frozen=True)
class CategoryRule:
    keyword: str
    category: str
    priority: int = 0


def category_for(sku: str, name: str, rules: Iterable[CategoryRule]) -> str:
    text = f"{sku} {name}".lower()
    matches = [rule for rule in rules if rule.keyword and rule.keyword.lower() in text]
    if not matches:
        return DEFAULT_CATEGORY
    best = min(matches, key=lambda rule: (-rule.priority, -len(rule.keyword), rule.keyword.lower()))
    return best.category
