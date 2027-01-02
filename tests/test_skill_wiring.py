"""章节 skill 接入写作/评审提示词；未配置时必须完全不影响既有行为。"""

from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.context import build_skill_block, outline_sections
from solution_writer.services.writing import build_review_input, build_writing_prompt


def test_outline_sections_returns_child_headings():
    md = (
        "# 方案\n\n## 6 施工方案\n\n### 6.5 抱杆组装\n\n### 6.6 内拉线安装\n\n"
        "## 7 质量检验\n\n### 7.1 检验标准\n"
    )
    assert outline_sections(md, "6 施工方案") == ("6.5 抱杆组装", "6.6 内拉线安装")
    assert outline_sections(md, "7 质量检验") == ("7.1 检验标准",)
    assert outline_sections(md, "不存在的章") == ()


def test_build_skill_block_disabled_by_default(make_app):
    app = make_app()
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("测试项目")["id"]
    assert build_skill_block(ctx, pid, {"title": "2 工程概况"}) == ""


def test_build_skill_block_hits_chapter_skill(make_app):
    app = make_app(skills_template="tower-erection")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("测试项目")["id"]
    block = build_skill_block(ctx, pid, {"title": "2 工程概况"})
    assert "本章写作规范" in block
    assert "02-工程概况" in block


def test_build_skill_block_with_procedure_override(make_app):
    app = make_app(skills_template="tower-erection", skills_procedure="双平臂抱杆")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("测试项目")["id"]
    block = build_skill_block(ctx, pid, {"title": "6 施工方案"})
    assert "06-施工方案" in block


def test_writing_prompt_carries_skill_block():
    prompt = build_writing_prompt(
        project_name="P", order_index=1, total=2, level=2, title="工程概况",
        outline_note="", outline_toc="", params_block="", summaries="",
        experience_block="", target_chars=1200, project_id="pid", files_dir="d",
        skill_block="【本章写作规范】\n要求：\n- 先结论后表格",
    )
    assert "本章写作规范" in prompt
    assert "先结论后表格" in prompt


def test_review_input_carries_skill_block():
    text = build_review_input("标题", "", "正文", "", "", "",
                              "【本章写作规范】\n自检项：\n- 腰环间距与计算书一致")
    assert "评审须逐条核对" in text
    assert "腰环间距与计算书一致" in text
