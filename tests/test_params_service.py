"""参数服务纯函数测试（docs/m2-design.md §9.2/§9.3——归一/合并/截断/抑制）。"""
from solution_writer.services.params import (
    filter_suppressed,
    merge_candidates,
    normalize_name,
    truncate_candidates,
)


def test_normalize_name():
    assert normalize_name("  工期　（总）  ") == "工期 (总)"  # 全角空格→半角空格后合并连续
    assert normalize_name("ＡＢＣ１２３") == "ABC123"   # NFKC 转半角，不小写（I10）
    assert normalize_name("a  b　c") == "a b c"
    assert normalize_name("S12700E 光模块") == "S12700E 光模块"  # 大小写保留


def _item(name, value, unit="", *, seq=0, kind="item", citations=None):
    return {"canonical_name": name, "unit": unit, "value": value, "kind": kind,
            "occurrences": 1, "citations": citations or [], "note": "",
            "first_seq": seq}


def test_merge_same_key_value_occurrences_and_citation_cap():
    items = [_item("工期", "90", "天", seq=0, citations=["c1"]),
             _item("工期", "90", "天", seq=1, citations=["c2", "c1"]),
             _item("工期", "90", "天", seq=2, citations=[f"c{i}" for i in range(8)])]
    cands, conflicts = merge_candidates(items)
    assert len(cands) == 1
    assert cands[0]["occurrences"] == 3
    assert len(cands[0]["citations"]) == 5                  # 引用合并去重 ≤5
    assert conflicts == set()


def test_merge_same_name_different_value_is_conflict():
    items = [_item("工期", "90", "天", seq=0),
             _item("工期", "120", "天", seq=1)]
    cands, conflicts = merge_candidates(items)
    assert len(cands) == 2
    assert conflicts == {("工期", "天")}


def test_truncate_non_conflict_by_occurrences_conflict_exempt():
    items = ([_item(f"参数{i}", "v", seq=i * 2, ) for i in range(70)] +
             [_item("工期", f"{v}", "天", seq=200 + j) for j, v in enumerate(["90", "120"])])
    # 给前 60 个非冲突项做出现次数区分：只有前 60 保留（occurrences 全 1 → 首次出现序）
    cands, _conflicts = merge_candidates(items)
    kept, truncated = truncate_candidates(cands, limit=60)
    assert len(kept) == 62                                  # 60 非冲突 + 2 冲突（不占额度）
    assert truncated == len(cands) - 62


def test_filter_suppressed_by_key():
    items = [_item("工期", "90", "天"), _item("工期", "120", "天")]
    kept = filter_suppressed(items, {("工期", "天", "90")})
    assert [c["value"] for c in kept] == ["120"]
