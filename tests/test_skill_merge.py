"""章节 skill 解析/匹配/合并（任意粒度）单元测试。"""

from __future__ import annotations

from pathlib import Path

from solution_writer.services.skills import (
    Skill,
    SkillStore,
    merge_skills,
    parse_frontmatter,
    render_skill_block,
)

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "solution_writer" / "templates"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ------------------------------------------------------------------ 解析


def test_parse_frontmatter_scalar_inline_and_block_lists():
    meta, body = parse_frontmatter(
        '---\nchapter: "06 施工方案"\nrequirements: [a, b]\n'
        "guardrails:\n  - 参数一致\n  - 术语统一\n---\n## 写作要求\n正文"
    )
    assert meta["chapter"] == "6 施工方案" or meta["chapter"] == "06 施工方案"
    assert meta["requirements"] == ["a", "b"]
    assert meta["guardrails"] == ["参数一致", "术语统一"]
    assert body.startswith("## 写作要求")


def test_no_frontmatter_keeps_body():
    meta, body = parse_frontmatter("## 只有正文")
    assert meta == {}
    assert body == "## 只有正文"


# ------------------------------------------------------------------ 匹配


def test_chapter_skill_hit_by_numbered_title(tmp_path: Path):
    _write(tmp_path, "tpl/02-工程概况.md",
           "---\nchapter: 02 工程概况\nrequirements: [给规模]\n---\n正文\n")
    store = SkillStore.load(tmp_path, "tpl")
    eff = store.resolve("2 工程概况")
    assert eff.missing is False
    assert eff.matched_paths == ("02-工程概况",)
    assert eff.requirements == ("给规模",)


def test_section_skill_hit_by_alias_and_regex(tmp_path: Path):
    _write(tmp_path, "tpl/06-施工方案.md",
           "---\nchapter: 06 施工方案\n---\n章级\n")
    _write(tmp_path, "tpl/06-施工方案/05-抱杆组装.md",
           "---\nchapter: 抱杆组装环节\nmatch: 抱杆(组装|组立)\n---\n节级\n")
    store = SkillStore.load(tmp_path, "tpl")
    eff = store.resolve("6 施工方案", ("6.5 抱杆组装",))
    assert set(eff.matched_paths) == {"06-施工方案", "06-施工方案/05-抱杆组装"}
    assert eff.layers == 2


def test_missing_chapter_falls_back_to_global(tmp_path: Path):
    _write(tmp_path, "tpl/_global.md",
           "---\nrequirements: [统一术语]\n---\n全局规范\n")
    store = SkillStore.load(tmp_path, "tpl")
    eff = store.resolve("9 现场应急处置措施")
    assert eff.missing is True
    assert eff.requirements == ("统一术语",)
    assert eff.matched_paths == ()


# ------------------------------------------------------------------ 合并


def test_section_body_overrides_same_heading_and_appends_new(tmp_path: Path):
    _write(tmp_path, "tpl/06-施工方案.md",
           "---\nchapter: 06 施工方案\nrequirements: [章级要求]\n---\n"
           "## 写作要求\n章级写法\n## 顺序\n章级顺序\n")
    _write(tmp_path, "tpl/06-施工方案/05-抱杆组装.md",
           "---\nchapter: 抱杆组装\nrequirements: [节级要求]\n---\n"
           "## 写作要求\n节级写法\n## 图位\n必引腰环图\n")
    store = SkillStore.load(tmp_path, "tpl")
    eff = store.resolve("6 施工方案", ("6.5 抱杆组装",))
    assert eff.requirements == ("章级要求", "节级要求")
    assert "节级写法" in eff.body and "章级写法" not in eff.body
    assert "## 顺序" in eff.body and "## 图位" in eff.body


def test_disable_removes_parent_item(tmp_path: Path):
    parent = Skill(scope_path="06-施工方案", layer=0,
                   meta={"requirements": ["必须给出工序图", "必须给出工期"]}, body="")
    child = Skill(scope_path="06-施工方案/07-塔身吊装", layer=0,
                  meta={"disable": ["工序图"]}, body="")
    eff = merge_skills((parent, child))
    assert eff.requirements == ("必须给出工期",)


def test_procedure_override_same_path_wins(tmp_path: Path):
    _write(tmp_path, "tpl/06-施工方案/05-抱杆组装.md",
           "---\nchapter: 抱杆组装\nrequirements: [摇臂下支座拉线验算]\n---\n基础\n")
    _write(tmp_path, "procedures/双平臂抱杆/06-施工方案/05-抱杆组装.md",
           "---\nchapter: 抱杆组装\nrequirements: [平臂平衡拉线验算]\n"
           'disable: ["摇臂下支座拉线验算"]\n---\n覆盖\n')
    store = SkillStore.load(tmp_path, "tpl", procedure="双平臂抱杆")
    eff = store.resolve("6 施工方案", ("6.5 抱杆组装",))
    assert eff.requirements == ("平臂平衡拉线验算",)
    assert eff.chain[-1].layer == 1


# ------------------------------------------------------------------ 渲染


def test_render_includes_sections_and_matches():
    eff = merge_skills((
        Skill(scope_path="_global", layer=0, meta={"requirements": ["统一术语"]}, body=""),
        Skill(scope_path="02-工程概况", layer=0,
              meta={"chapter": "02 工程概况", "requires": ["param:电压等级"]},
              body="先结论后表格"),
    ))
    text = render_skill_block(eff)
    assert "命中：02-工程概况" in text
    assert "param:电压等级" in text
    assert "先结论后表格" in text


def test_render_budget_drops_examples_first():
    examples = tuple(f"范例片段{i}" + "很长的内容" * 40 for i in range(3))
    eff = merge_skills((
        Skill(scope_path="02-工程概况", layer=0,
              meta={"chapter": "02 工程概况", "requirements": ["必需要求"], "examples": list(examples)},
              body="正文"),
    ))
    text = render_skill_block(eff, budget=300)
    assert "必需要求" in text
    assert "范例片段0" not in text
    assert len(text) <= 400


# ------------------------------------------------------------ 仓库内模板库


def test_repo_template_tree_loads():
    store = SkillStore.load(TEMPLATES, "tower-erection", procedure="落地双摇臂抱杆")
    assert len(store) >= 4
    eff = store.resolve("6 施工方案", ("6.5 抱杆组装",))
    assert eff.missing is False
    assert any("抱杆组装" in path for path in eff.matched_paths)
