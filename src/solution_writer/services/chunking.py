"""切块服务——docs/m1-design.md §8.1 七规则（纯函数，无 IO）。

块字段：chunk_index(0起)/heading_path/page_numbers/char_start/char_end/text。
粒度逐字：目标块长 400–800 中文字符；段落 >1000 按 。！？ 句切重组；表格
>1000 按行切分、块尾 [表格分片 i/n]；短节 <50 字符并入前块；#–#### 为标题层级。

页码对齐（§8.1）：middle.json 的 content_list 段落与 md 段落按出现顺序一一
对应——md 内容组（段落/表格/图片行）带全局序号 seq，顺序映射元素 page_idx；
结构不符或长度差异 >20% 时整体置空（裁决 4，宁可缺页码不可错页码）。
"""

import re
from pathlib import Path
from typing import TypedDict

__all__ = ["chunk_document"]

_TITLE_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_DEEP_TITLE_RE = re.compile(r"^#{5,}\s*")
_IMAGE_LINE_RE = re.compile(r"^!\[.*?\]\((.*?)\)\s*$")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？])")
_TABLE_TAG_RE = re.compile(r"\s*\[表格分片 \d+/\d+\]")   # 短节统计时剥离分片标注

TARGET_MIN = 400      # 聚合目标下限（§8.1）
TARGET_MAX = 800      # 聚合目标上限（§8.1）
SPLIT_LIMIT = 1000    # 句切/表格分片阈值（§8.1）
SHORT_SECTION = 50    # 短节阈值（§8.1 规则 5）
ALIGN_TOLERANCE = 0.2  # 页码对齐长度容差（裁决 4）


def _visible_len(s: str) -> int:
    return len("".join(s.split()))


def _split_long_paragraph(text: str, start: int, seq: int) -> list[dict]:
    """>1000 字符段落按句切（。！？）贪心重组为 ≤1000 的片，offset 按原文切片累积。"""
    if _visible_len(text) <= SPLIT_LIMIT:
        return [{"kind": "para", "text": text, "start": start,
                 "end": start + len(text), "seqs": (seq,)}]
    sentences = [s for s in _SENT_SPLIT_RE.split(text) if s]
    pieces: list[dict] = []
    cur: list[str] = []
    cur_len = 0
    cur_off = 0
    for s in sentences:
        s_len = _visible_len(s)
        if cur and cur_len + s_len > SPLIT_LIMIT:
            joined = "".join(cur)
            pieces.append({"kind": "para", "text": joined,
                           "start": start + cur_off,
                           "end": start + cur_off + len(joined), "seqs": (seq,)})
            cur_off += len(joined)
            cur, cur_len = [], 0
        cur.append(s)
        cur_len += s_len
    if cur:
        joined = "".join(cur)
        pieces.append({"kind": "para", "text": joined,
                       "start": start + cur_off,
                       "end": start + cur_off + len(joined), "seqs": (seq,)})
    return pieces


def _aggregate(paras: list[dict]) -> list[dict]:
    """段落贪心聚合（规则 2/裁决 7）：长段落先句切（>1000），+下一段 >800 且
    当前 ≥400 → 封块。"""
    expanded: list[dict] = []
    for p in paras:
        if _visible_len(p["text"]) > SPLIT_LIMIT:
            expanded.extend(_split_long_paragraph(p["text"], p["start"], p["seqs"][0]))
        else:
            expanded.append(p)
    blocks: list[dict] = []
    cur: list[str] = []
    cur_seqs: set[int] = set()
    cur_len = 0
    cur_start = cur_end = 0
    for p in expanded:
        if cur and cur_len + _visible_len(p["text"]) > TARGET_MAX and cur_len >= TARGET_MIN:
            blocks.append({"text": "".join(cur), "char_start": cur_start,
                           "char_end": cur_end, "seqs": cur_seqs})
            cur, cur_seqs, cur_len = [], set(), 0
        if not cur:
            cur_start = p["start"]
        cur.append(p["text"])
        cur_seqs |= set(p["seqs"])
        cur_len += _visible_len(p["text"])
        cur_end = p["end"]
    if cur:
        blocks.append({"text": "".join(cur), "char_start": cur_start,
                       "char_end": cur_end, "seqs": cur_seqs})
    return blocks


def _table_chunks(group: dict) -> list[dict]:
    """表格独立成块（规则 3）；>1000 按行重组 ≤1000 分片，尾部 [表格分片 i/n]。

    group 为整张表的扫描组（lines 为行条目）；所有分片共享该表的 seq
    （审查修复 I3——content_list 元素语义对齐）。
    """
    rows = group["lines"]
    if not rows:
        return []
    table_text = group["text"]
    start, end, seqs = group["start"], group["end"], group["seqs"]
    # 表格分片按原文长度判定（含 | 结构符）；段落聚合仍用可见中文字符
    if len(table_text) <= SPLIT_LIMIT:
        return [{"text": table_text, "char_start": start, "char_end": end,
                 "seqs": set(seqs)}]
    groups: list[list[dict]] = []
    cur: list[dict] = []
    cur_len = 0
    for r in rows:
        if cur and cur_len + len(r["text"]) > SPLIT_LIMIT:
            groups.append(cur)
            cur, cur_len = [], 0
        cur.append(r)
        cur_len += len(r["text"])
    if cur:
        groups.append(cur)
    n = len(groups)
    return [{"text": "".join(r["text"] for r in g) + f"\n[表格分片 {i}/{n}]",
             "char_start": g[0]["start"], "char_end": g[-1]["end"],
             "seqs": set(seqs)}
            for i, g in enumerate(groups, start=1)]


def _parse_middle_pages(middle: dict | None) -> list[int | None] | None:
    """裁决 4：取 content_list（顶层 list 或 pdf_parse_result/content_list 键），
    返回按序 page_idx 列表（缺 page_idx 的元素占位 None）；结构不符返回 None。"""
    if not isinstance(middle, dict):
        return None
    data = middle
    for key in ("pdf_parse_result", "content_list"):
        if isinstance(middle.get(key), list):
            data = middle[key]
            break
    if not isinstance(data, list):
        return None
    return [it.get("page_idx") if isinstance(it, dict) else None for it in data]


class ContentGroup(TypedDict, total=False):
    """扫描产出的内容组（段落/表格/图片行，各占一个 seq——审查修复 I3 语义）。"""

    kind: str                      # para | table | image
    text: str
    start: int
    end: int
    seqs: tuple[int, ...]
    ref: str                       # image 组：markdown 引用路径
    lines: list[dict]              # table 组：行条目（分片用）


class Section(TypedDict):
    heading_path: str
    groups: list[ContentGroup]


def _scan(text: str) -> tuple[list[Section], int]:
    """扫描阶段：md → 节列表（每节含内容组）+ 内容组总数（页码对齐分母）。"""
    sections: list[Section] = []
    stack: list[str] = []
    groups: list[ContentGroup] = []
    seq = 0
    offset = 0
    buf: list[str] = []
    buf_start = 0
    buf_seq = -1
    table_buf: list[dict] = []

    def close_buf():
        nonlocal buf, buf_seq, seq
        if buf:
            joined = "".join(buf)
            groups.append({"kind": "para", "text": joined, "start": buf_start,
                           "end": buf_start + len(joined), "seqs": (buf_seq,)})
            seq += 1
            buf = []

    def close_table():
        nonlocal table_buf, seq
        if table_buf:
            text = "".join(r["text"] for r in table_buf)
            groups.append({"kind": "table", "text": text, "start": table_buf[0]["start"],
                           "end": table_buf[-1]["end"], "seqs": (seq,),
                           "lines": table_buf})
            seq += 1
            table_buf = []

    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        stripped = line.strip()
        m = _TITLE_RE.match(stripped)
        if m:
            close_buf()
            close_table()
            if groups:
                sections.append({"heading_path": " > ".join(stack), "groups": groups})
                groups = []
            level = len(m.group(1))
            del stack[level - 1:]
            stack.append(m.group(2))
        elif _DEEP_TITLE_RE.match(stripped):
            close_table()
            if not buf:
                buf_start = offset
                buf_seq = seq
            seq += 1                      # 深层标题占一个内容组（并入当前节）
            buf.append(line)
        elif stripped.startswith("|"):
            close_buf()
            table_buf.append({"text": line, "start": offset, "end": end})
        elif not stripped:
            close_buf()
            close_table()                 # 空行结束当前表（相邻两张表各自独立）
        else:
            if _IMAGE_LINE_RE.match(stripped):
                close_buf()
                close_table()
                seq += 1                  # 图片独立行整行剔除（规则 4），占序号
                groups.append({"kind": "image", "text": stripped, "start": offset,
                               "end": end, "seqs": (seq - 1,),
                               "ref": _IMAGE_LINE_RE.match(stripped).group(1)})
            else:
                close_table()
                if not buf:
                    buf_start = offset
                    buf_seq = seq
                buf.append(line)
        offset = end
    close_buf()
    close_table()
    if groups:
        sections.append({"heading_path": " > ".join(stack), "groups": groups})
    return sections, seq


def _build_chunks(sections: list[Section], pages: list[int | None] | None,
                  total_seqs: int) -> list[dict]:
    """聚合（规则 2/3）→ 短节合并（规则 5）→ 页码对齐（防御置空）。"""
    chunks: list[dict] = []
    for sec in sections:
        items: list[dict] = []
        paras = [g for g in sec["groups"] if g["kind"] == "para"]
        tables = [g for g in sec["groups"] if g["kind"] == "table"]
        items += _aggregate(paras)
        for t in tables:                          # 每张表独立成块
            items += _table_chunks(t)
        items.sort(key=lambda x: x["char_start"])
        for it in items:
            chunks.append({"chunk_index": len(chunks),
                           "heading_path": sec["heading_path"],
                           "page_numbers": "",
                           "char_start": it["char_start"], "char_end": it["char_end"],
                           "text": it["text"], "_seqs": it["seqs"]})

    merged: list[dict] = []
    for sec, sec_chunks in _by_section(chunks):
        body = sum(_visible_len(_TABLE_TAG_RE.sub("", c["text"])) for c in sec_chunks)
        if merged and body < SHORT_SECTION:
            prev = merged[-1]
            for c in sec_chunks:
                prev["text"] = prev["text"].rstrip("\n") + "\n" + c["text"]
                prev["char_end"] = c["char_end"]
                prev["_seqs"] |= c["_seqs"]
        else:
            merged.extend(sec_chunks)
    chunks = merged
    for i, c in enumerate(chunks):
        c["chunk_index"] = i

    if pages is not None and chunks:
        n_elems = len(pages)
        if total_seqs > 0 and abs(n_elems - total_seqs) <= max(total_seqs, 1) * ALIGN_TOLERANCE + 2:
            for c in chunks:
                vals = sorted({p for s in c["_seqs"]
                               if s < n_elems and (p := pages[s]) is not None})
                c["page_numbers"] = ",".join(str(v) for v in vals)
    return chunks


def _collect_images(sections: list[Section], chunks: list[dict],
                    images_dir: Path | None,
                    pages: list[int | None] | None) -> list[dict]:
    """图片登记（规则 4 / 裁决 3）：磁盘 images/ 目录 + markdown 引用归属。"""
    images_rows: list[dict] = []
    refs: dict[str, dict] = {}
    for sec in sections:
        for g in sec["groups"]:
            if g["kind"] == "image" and g.get("ref"):
                refs[Path(g["ref"]).name] = {"ref": g["ref"],
                                             "seq": next(iter(g["seqs"]))}
    if images_dir is None:
        return images_rows
    img_dir = images_dir / "images"
    if not img_dir.is_dir():
        return images_rows
    for f in sorted(img_dir.iterdir()):
        if not f.is_file():
            continue
        entry = {"zip_entry_name": f"images/{f.name}",
                 "stored_path": str(f),
                 "markdown_ref": None, "chunk_index": None, "page_no": None}
        hit = refs.get(f.name)
        if hit:
            entry["markdown_ref"] = hit["ref"]
            entry["page_no"] = _page_of(pages, hit["seq"])
            owner = _chunk_of(chunks, hit["seq"])
            if owner is not None:
                entry["chunk_index"] = owner["chunk_index"]
        images_rows.append(entry)
    return images_rows


def chunk_document(text: str, middle: dict | None = None,
                   images_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """§8.1 七规则切块。返回 (chunks, images_rows)。

    chunks 键：chunk_index/heading_path/page_numbers/char_start/char_end/text。
    images_rows 键：zip_entry_name/stored_path/markdown_ref/chunk_index(归属块
    序号，未引用 None)/page_no(对齐成功时取引用所在内容组页码)。图片登记以磁盘
    为准（裁决 3）：md 引用但磁盘缺失的图不登记。

    阶段：扫描（_scan）→ 聚合/短节合并/页码（_build_chunks）→ 图片（_collect_images）。
    """
    sections, total_seqs = _scan(text)
    pages = _parse_middle_pages(middle)
    chunks = _build_chunks(sections, pages, total_seqs)
    images_rows = _collect_images(sections, chunks, images_dir, pages)
    for c in chunks:
        c.pop("_seqs", None)
    return chunks, images_rows
    # ---- 扫描：内容组（para/table/image 各占一个 seq）按节归组 ----
    # 整张表共享一个 seq（审查修复 I3）：content_list 里一张表是一个元素，
    # 顺序映射才不错位；连续 | 行累积为一个 table group。
    sections: list[dict] = []          # {heading_path, groups}
    stack: list[str] = []
    groups: list[dict] = []
    seq = 0
    offset = 0
    buf: list[str] = []
    buf_start = 0
    buf_seq = -1
    table_buf: list[dict] = []

    def close_buf():
        nonlocal buf, buf_seq, seq
        if buf:
            joined = "".join(buf)
            groups.append({"kind": "para", "text": joined, "start": buf_start,
                           "end": buf_start + len(joined), "seqs": (buf_seq,)})
            seq += 1                     # 每个内容组（段落/表格/图片行）占一个 seq
            buf = []

    def close_table():
        nonlocal table_buf, seq
        if table_buf:
            text = "".join(r["text"] for r in table_buf)
            groups.append({"kind": "table", "text": text, "start": table_buf[0]["start"],
                           "end": table_buf[-1]["end"], "seqs": (seq,),
                           "lines": table_buf})
            seq += 1
            table_buf = []

    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        stripped = line.strip()
        m = _TITLE_RE.match(stripped)
        if m:
            close_buf()
            close_table()
            if groups:
                sections.append({"heading_path": " > ".join(stack), "groups": groups})
                groups = []
            level = len(m.group(1))
            del stack[level - 1:]
            stack.append(m.group(2))
        elif _DEEP_TITLE_RE.match(stripped):
            close_table()
            if not buf:
                buf_start = offset
                buf_seq = seq
            seq += 1                      # 深层标题占一个内容组（并入当前节）
            buf.append(line)
        elif stripped.startswith("|"):
            close_buf()
            table_buf.append({"text": line, "start": offset, "end": end})
        elif not stripped:
            close_buf()
            close_table()                 # 空行结束当前表（相邻两张表各自独立）
        else:
            if _IMAGE_LINE_RE.match(stripped):
                close_buf()
                close_table()
                seq += 1                  # 图片独立行整行剔除（规则 4），占序号
                groups.append({"kind": "image", "text": stripped, "start": offset,
                               "end": end, "seqs": (seq - 1,),
                               "ref": _IMAGE_LINE_RE.match(stripped).group(1)})
            else:
                close_table()
                if not buf:
                    buf_start = offset
                    buf_seq = seq
                buf.append(line)
        offset = end
    close_buf()
    close_table()
    if groups:
        sections.append({"heading_path": " > ".join(stack), "groups": groups})

    # ---- 聚合成块（规则 2/3）----
    chunks: list[dict] = []
    for sec in sections:
        items: list[dict] = []
        paras = [g for g in sec["groups"] if g["kind"] == "para"]
        tables = [g for g in sec["groups"] if g["kind"] == "table"]
        items += _aggregate(paras)
        for t in tables:                          # 每张表独立成块（审查修复 M1 同步收口）
            items += _table_chunks(t)
        items.sort(key=lambda x: x["char_start"])
        for it in items:
            chunks.append({"chunk_index": len(chunks),
                           "heading_path": sec["heading_path"],
                           "page_numbers": "",
                           "char_start": it["char_start"], "char_end": it["char_end"],
                           "text": it["text"], "_seqs": it["seqs"]})

    # ---- 短节合并（规则 5）：节内容（段落+表格）<50 → 并入前块，heading_path 沿用前块 ----
    merged: list[dict] = []
    for sec, sec_chunks in _by_section(chunks):
        body = sum(_visible_len(_TABLE_TAG_RE.sub("", c["text"])) for c in sec_chunks)
        if merged and body < SHORT_SECTION:
            prev = merged[-1]
            for c in sec_chunks:
                prev["text"] = prev["text"].rstrip("\n") + "\n" + c["text"]
                prev["char_end"] = c["char_end"]
                prev["_seqs"] |= c["_seqs"]
        else:
            merged.extend(sec_chunks)
    chunks = merged
    for i, c in enumerate(chunks):
        c["chunk_index"] = i

    # ---- 页码对齐（顺序映射，防御置空）----
    pages = _parse_middle_pages(middle)
    if pages is not None and chunks:
        n_elems = len(pages)
        n_groups = seq
        if n_groups > 0 and abs(n_elems - n_groups) <= max(n_groups, 1) * ALIGN_TOLERANCE + 2:
            for c in chunks:
                vals = sorted({p for s in c["_seqs"]
                               if s < n_elems and (p := pages[s]) is not None})
                c["page_numbers"] = ",".join(str(v) for v in vals)

    # ---- 图片登记（规则 4 / 裁决 3）：磁盘 images/ 目录 + markdown 引用归属 ----
    images_rows: list[dict] = []
    refs: dict[str, dict] = {}
    for sec in sections:
        for g in sec["groups"]:
            if g["kind"] == "image" and g.get("ref"):
                refs[Path(g["ref"]).name] = {"ref": g["ref"], "seq": next(iter(g["seqs"]))}
    if images_dir is not None:
        img_dir = images_dir / "images"
        if img_dir.is_dir():
            for f in sorted(img_dir.iterdir()):
                if not f.is_file():
                    continue
                entry = {"zip_entry_name": f"images/{f.name}",
                         "stored_path": str(f),
                         "markdown_ref": None, "chunk_index": None, "page_no": None}
                hit = refs.get(f.name)
                if hit:
                    entry["markdown_ref"] = hit["ref"]
                    entry["page_no"] = _page_of(pages, hit["seq"])
                    owner = _chunk_of(chunks, hit["seq"])
                    if owner is not None:
                        entry["chunk_index"] = owner["chunk_index"]
                images_rows.append(entry)

    for c in chunks:
        c.pop("_seqs", None)

    return chunks, images_rows


def _page_of(pages: list[int | None] | None, seq: int) -> int | None:
    if pages is None or seq >= len(pages):
        return None
    return pages[seq]


def _chunk_of(chunks: list[dict], seq: int) -> dict | None:
    """引用所在块：图片行自身不进块（规则 4 剔除），归属『包含/紧邻其引用的
    切块』（§7 images.chunk_id 注释）——先找包含该 seq 的块，否则相邻 seq 的块。"""
    for s in (seq, seq - 1, seq + 1):
        for c in chunks:
            if s in c.get("_seqs", set()):
                return c
    return None


def _by_section(chunks: list[dict]):
    """chunks 按来源节分组（保持顺序）；短节合并的节级判定用。"""
    out: list[tuple[str, list[dict]]] = []
    for c in chunks:
        if out and out[-1][0] == c["heading_path"]:
            out[-1][1].append(c)
        else:
            out.append((c["heading_path"], [c]))
    return out
