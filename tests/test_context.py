"""上下文预算装配纯函数测试（docs/m2-design.md §11.2；PR #25 target_chars 裁决）。"""

from solution_writer.services.context import (
    build_outline_toc,
    format_experience_block,
    format_params_block,
    select_params,
    template_target_chars,
)


def _ch(order, title, level=1, note=""):
    return {"order_index": order, "title": title, "level": level, "outline_note": note}


def _param(name, value, unit="", status="confirmed", occurrences=1, kind="item"):
    return {"canonical_name": name, "value": value, "unit": unit, "status": status,
            "occurrences": occurrences, "kind": kind}


# ------------------------------------------------------------ 大纲目录


def test_toc_includes_indent_and_truncated_note():
    chapters = [_ch(1, "概述", 1, "要" * 100), _ch(2, "架构", 2, "短要点")]
    toc = build_outline_toc(chapters)
    assert "概述" in toc and "架构" in toc
    assert "  架构" in toc                      # level 2 缩进
    assert "要" * 60 in toc                     # note 截断至 60 字
    assert "要" * 61 not in toc


def test_toc_over_budget_degrades_to_titles_only():
    chapters = [_ch(i, f"第{i}章", 1, "长要点" * 30) for i in range(1, 40)]
    toc = build_outline_toc(chapters, budget=200)
    assert "长要点" not in toc
    assert "第1章" in toc and "第39章" in toc


# ------------------------------------------------------------ 参数筛选


def test_select_params_hit_priority_and_status_filter():
    params = [
        _param("工期", "90", "天"),                          # title 命中
        _param("预算", "500", "万元", status="rejected"),    # 永不注入
        _param("面积", "200", "㎡", status="candidate"),     # 永不注入
        _param("带宽", "1000", "Mbps", status="modified"),   # note 命中值
    ]
    selected = select_params(params, "工期与进度", "带宽要求 1000 以上")
    names = [p["canonical_name"] for p in selected]
    assert "工期" in names and "带宽" in names
    assert "预算" not in names and "面积" not in names


def test_select_params_fill_to_min_by_occurrences():
    params = [_param("工期", "90", "天")]                    # 1 条命中
    params += [_param(f"参数{i}", str(i), occurrences=i) for i in range(1, 15)]
    selected = select_params(params, "工期", "", limit=20, min_fill=8)
    assert len(selected) == 8
    assert selected[0]["canonical_name"] == "工期"           # 命中优先
    fills = [p["canonical_name"] for p in selected[1:]]
    assert fills == [f"参数{i}" for i in range(14, 7, -1)]   # occurrences 降序补足


def test_select_params_caps_limit_and_table_kind():
    params = [_param(f"表{i}", "列: …", kind="table", occurrences=100 - i)
              for i in range(6)]
    params += [_param(f"项{i}", str(i), occurrences=50 - i) for i in range(30)]
    selected = select_params(params, "无命中标题", "", limit=20, min_fill=8)
    assert len(selected) <= 20
    assert sum(1 for p in selected if p["kind"] == "table") <= 3


def test_format_params_block_conflict_annotation():
    selected = [_param("工期", "90", "天"), _param("工期", "120", "天")]
    block = format_params_block(selected, {("工期", "天")})
    assert "工期：90 天" in block and "工期：120 天" in block
    assert block.count("资料存在多个取值") == 2
    plain = format_params_block([_param("预算", "500", "万元")], set())
    assert "预算：500 万元" in plain and "多个取值" not in plain


def test_format_params_block_respects_char_budget():
    # 审查发现 4：参数块须受 1.5k 字符预算约束，长取值不得无限铺开
    selected = [_param(f"参数{i}", "值" * 200) for i in range(20)]
    block = format_params_block(selected, set())
    assert len(block) <= 1500
    assert block.count("\n") < len(selected) - 1        # 后续长行被预算截停
    assert format_params_block(selected[:1], set(), budget=10) == "参数0：" + "值" * 200  # 至少保留首条


# ------------------------------------------------------------ 经验块


def test_experience_block_budget():
    items = [{"content": "规律" * 40} for _ in range(20)]    # 每条 80 字
    block = format_experience_block(items, budget=600)
    assert len(block) <= 600
    assert block.startswith("- ")


# ------------------------------------------------------------ 模板字数中位数


def test_template_target_chars_median_and_clamp():
    md = "# 一章\n\n" + "字" * 1000 + "\n# 二章\n\n" + "字" * 2000 + "\n# 三章\n\n" + "字" * 3000
    assert template_target_chars(md) == 2000                 # 中位数
    low = "# 一章\n\n" + "字" * 100
    assert template_target_chars(low) == 500                 # clamp 下限
    high = "# 一章\n\n" + "字" * 9000
    assert template_target_chars(high) == 4000               # clamp 上限
    assert template_target_chars("没有标题的文本") is None


def test_template_target_chars_ignores_fenced_hash():
    md = "# 真章\n\n```\n# 伪标题\n```\n\n" + "字" * 1200
    assert template_target_chars(md) == 1200                 # 围栏内 # 不算章


def test_template_target_chars_uses_most_frequent_heading_level():
    # 审查发现 2：`# 文档名 + ## 章节` 的模板不能算成单章（否则中位数≈全文并顶到 4000）
    md = "# 特高压组塔方案\n\n" + "".join(
        f"## 第{i}章\n\n" + "字" * n + "\n\n" for i, n in enumerate([1000, 2000, 3000], 1))
    assert template_target_chars(md) == 2000                 # 按 ## 切出的三章中位数


def test_resolve_target_chars_priority(make_app, tmp_path):
    from solution_writer.repositories.chapters import ChaptersRepo
    from solution_writer.repositories.files import FileRepo
    from solution_writer.repositories.projects import ProjectRepo
    from solution_writer.services.context import resolve_target_chars

    app = make_app(chapter_target_chars=1500)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    assert resolve_target_chars(ctx, pid) == 1500            # 显式配置优先

    app2 = make_app()
    ctx2 = app2.state.ctx
    pid2 = ProjectRepo(ctx2.db).create("P2")["id"]
    assert resolve_target_chars(ctx2, pid2) == 2000          # 无模板回退

    md_path = tmp_path / "template.md"
    md_path.write_text("# 一章\n\n" + "字" * 1800, encoding="utf-8")
    FileRepo(ctx2.db).create(file_id="tf1", project_id=pid2, category="template",
                             original_filename="t.docx", stored_path=str(md_path),
                             file_size=1, mime_type="application/octet-stream")
    FileRepo(ctx2.db).update("tf1", parse_status="completed",
                             markdown_path=str(md_path))
    assert resolve_target_chars(ctx2, pid2) == 1800          # 模板中位数

    cid = ChaptersRepo(ctx2.db).bulk_create(pid2, [
        {"order_index": 1, "title": "一章", "level": 1}])[0]
    chapter = ChaptersRepo(ctx2.db).get(cid)
    assert resolve_target_chars(ctx2, pid2, chapter) == 1800  # 章节无用户值 → 模板
    ChaptersRepo(ctx2.db).update(cid, target_chars=2500)
    chapter = ChaptersRepo(ctx2.db).get(cid)
    assert resolve_target_chars(ctx2, pid2, chapter) == 2500  # 章节级用户值最优先