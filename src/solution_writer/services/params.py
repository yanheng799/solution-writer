"""参数清单服务（docs/m2-design.md §9）。

纯函数（归一/合并/截断/抑制）可独立单测；抽取编排（run_params_extract）在
本文件后半（任务 4）。
"""

import re
import unicodedata

__all__ = ["filter_suppressed", "merge_candidates", "normalize_name",
           "truncate_candidates"]

_CITATION_CAP = 5
_TRUNCATE_LIMIT_DEFAULT = 60


def normalize_name(name: str) -> str:
    """§9.2：去首尾空白、合并连续空白、全角数字字母与括号转半角；转小写。"""
    s = name.strip()
    s = s.replace("\u3000", "")                     # 全角空格直接删除（中文语境）
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", " ", s)
    return s.lower()


def _merge_citations(a: list, b: list) -> list:
    merged: list = []
    for c in [*a, *b]:
        if c not in merged:
            merged.append(c)
        if len(merged) >= _CITATION_CAP:
            break
    return merged


def merge_candidates(raw_items: list[dict]) -> tuple[list[dict], set[tuple]]:
    """§9.3：分组键 (canonical_name, unit)——同 (键, value) 合并 occurrences+=1
    引用合并且 ≤5；同键不同值并存 → 冲突键集（T-10 派生）。

    输入 item 键：canonical_name/unit/value/kind/citations/note/first_seq。
    返回 (候选列表, 冲突键集 {(canonical_name, unit)})。
    """
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []                       # 首次出现顺序（截断稳定序）
    for item in raw_items:
        key = (item["canonical_name"], item["unit"])
        value = item["value"]
        full_key = key + (value,)
        if full_key not in merged:
            merged[full_key] = {
                "canonical_name": item["canonical_name"], "unit": item["unit"],
                "value": value, "kind": item.get("kind", "item"),
                "occurrences": item.get("occurrences", 1),
                "citations": list(item.get("citations", [])),
                "note": item.get("note", ""), "first_seq": item.get("first_seq", 0),
            }
            order.append(full_key)
        else:
            row = merged[full_key]
            row["occurrences"] += item.get("occurrences", 1)
            row["citations"] = _merge_citations(row["citations"],
                                                item.get("citations", []))

    # 冲突组：同一 (规范名, unit) 下 DISTINCT value > 1（T-10 派生口径）
    by_key: dict[tuple, set] = {}
    for full_key, row in merged.items():
        by_key.setdefault(full_key[:2], set()).add(row["value"])
    conflict_keys = {k for k, vals in by_key.items() if len(vals) > 1}

    cands = []
    for full_key in order:
        row = merged[full_key]
        row["is_conflict"] = full_key[:2] in conflict_keys
        cands.append(row)
    return cands, conflict_keys


def truncate_candidates(cands: list[dict], conflict_keys: set[tuple],
                        limit: int = _TRUNCATE_LIMIT_DEFAULT) -> tuple[list[dict], int]:
    """§9.3 截断：非冲突项按 occurrences 降序、首次出现顺序保留 limit 条；
    冲突项不占额度全保留。返回 (保留列表, 丢弃数)。"""
    conflict = [c for c in cands if c.get("is_conflict")]
    non_conflict = [c for c in cands if not c.get("is_conflict")]
    non_conflict.sort(key=lambda c: (-c["occurrences"], c.get("first_seq", 0)))
    kept = non_conflict[:limit] + conflict
    return kept, len(non_conflict) - limit if len(non_conflict) > limit else 0


def filter_suppressed(cands: list[dict], rejected_keys: set[tuple]) -> list[dict]:
    """§9.4 抑制：(canonical_name, unit, value) 命中 rejected 集的候选剔除。"""
    return [c for c in cands
            if (c["canonical_name"], c["unit"], c["value"]) not in rejected_keys]
