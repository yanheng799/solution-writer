"""章节 skill：解析、匹配与链式合并（docs 讨论稿 §"任意粒度 skill"）。

不依赖 PyYAML：frontmatter 仅支持 `key: 标量`、`key: [a, b]`、`key:` + `- item`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "DEFAULT_TEMPLATE_ROOT",
    "EffectiveSkill",
    "Skill",
    "SkillStore",
    "build_coverage",
    "chapter_titles_from_outline",
    "outline_sections",
    "parse_frontmatter",
    "render_skill_block",
]

DEFAULT_TEMPLATE_ROOT = Path(__file__).resolve().parent.parent / "templates"

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_INDEX_PREFIX = re.compile(r"^\d+(\.\d+)*[\s、.]*")
_SPACES = re.compile(r"\s+")

_LIST_KEYS = ("requirements", "guardrails", "forbidden", "requires",
              "calc_refs", "examples", "aliases", "disable")


# --------------------------------------------------------------------- 解析


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _parse_inline_list(value: str) -> list[str]:
    inner = value.strip()[1:-1].strip()
    if not inner:
        return []
    return [_unquote(part) for part in inner.split(",") if part.strip()]


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """返回 (meta, body)；无 frontmatter 时 meta 为空、body 为原文。"""
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text.strip()
    raw, body = match.group(1), match.group(2)
    meta: dict = {}
    pending_key: str | None = None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and pending_key is not None:
            meta[pending_key].append(_unquote(stripped[2:]))
            continue
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip(), value.strip()
        if not value:
            meta[key] = []
            pending_key = key
        elif value.startswith("[") and value.endswith("]"):
            meta[key] = _parse_inline_list(value)
            pending_key = None
        else:
            meta[key] = _unquote(value)
            pending_key = None
    return meta, body.strip()


# ---------------------------------------------------------------------- 模型


def _normalize(title: str) -> str:
    """去掉编号前后缀与空白，便于标题匹配（大纲可编辑、标题会改）。"""
    text = _INDEX_PREFIX.sub("", title.strip())
    text = text.replace("　", "")
    return _SPACES.sub("", text)


def _as_list(value) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(v) for v in value if str(v).strip())
    if isinstance(value, str) and value.strip():
        return (value.strip(),)
    return ()


@dataclass(frozen=True)
class Skill:
    scope_path: str
    layer: int
    meta: dict
    body: str

    @property
    def title(self) -> str:
        return str(self.meta.get("chapter") or Path(self.scope_path).name)

    @property
    def scope(self) -> str:
        if self.scope_path in ("_global", ""):
            return "global"
        return "chapter" if "/" not in self.scope_path else "section"

    @property
    def aliases(self) -> tuple[str, ...]:
        return _as_list(self.meta.get("aliases"))

    @property
    def match_pattern(self) -> str | None:
        pattern = self.meta.get("match")
        return pattern if isinstance(pattern, str) and pattern else None

    @property
    def disable(self) -> tuple[str, ...]:
        return _as_list(self.meta.get("disable"))

    def items(self, key: str) -> tuple[str, ...]:
        return _as_list(self.meta.get(key))

    def score(self, title: str) -> int:
        """命中得分：0 未命中。别名/正则/标题包含，越具体分越高。"""
        target = _normalize(title)
        if not target:
            return 0
        if target == _normalize(self.title):
            return 100
        for alias in self.aliases:
            if target == _normalize(alias):
                return 90
        if self.match_pattern:
            try:
                if re.search(self.match_pattern, title):
                    return 80
            except re.error:
                pass
        for alias in self.aliases:
            if _normalize(alias) and _normalize(alias) in target:
                return 60
        if _normalize(self.title) and _normalize(self.title) in target:
            return 50
        return 0


@dataclass(frozen=True)
class EffectiveSkill:
    chain: tuple[Skill, ...]
    body: str
    requirements: tuple[str, ...]
    guardrails: tuple[str, ...]
    forbidden: tuple[str, ...]
    requires: tuple[str, ...]
    calc_refs: tuple[str, ...]
    examples: tuple[str, ...]
    missing: bool

    @property
    def matched_paths(self) -> tuple[str, ...]:
        return tuple(s.scope_path for s in self.chain if s.scope != "global")

    @property
    def layers(self) -> int:
        return len([s for s in self.chain if s.scope != "global"])


# ---------------------------------------------------------------------- 合并


def _split_sections(body: str) -> list[tuple[str | None, list[str]]]:
    """按 `## 标题` 切段；首段标题为 None。"""
    sections: list[tuple[str | None, list[str]]] = []
    current: list[str] = []
    title: str | None = None
    for line in body.splitlines():
        match = _HEADING.match(line)
        if match:
            sections.append((title, current))
            title, current = match.group(1).strip(), []
        else:
            current.append(line)
    sections.append((title, current))
    return [(t, lines) for t, lines in sections if t is not None or any(l.strip() for l in lines)]


def _merge_body(chain: tuple[Skill, ...]) -> str:
    order: list[str | None] = []
    blocks: dict[str | None, str] = {}
    for skill in chain:
        for title, lines in _split_sections(skill.body):
            text = "\n".join(lines).strip()
            if title not in blocks:
                order.append(title)
                blocks[title] = text
            else:
                blocks[title] = text or blocks[title]  # 子层同名覆盖
    out: list[str] = []
    for title in order:
        text = blocks[title]
        if title is not None:
            if text:
                out.append(f"## {title}\n\n{text}")
            else:
                out.append(f"## {title}")
        elif text:
            out.append(text)
    return "\n\n".join(out).strip()


def _collect(chain: tuple[Skill, ...], key: str) -> tuple[str, ...]:
    seen: list[str] = []
    for skill in chain:
        for item in skill.items(key):
            if item not in seen:
                seen.append(item)
    return tuple(seen)


def merge_skills(chain: tuple[Skill, ...]) -> EffectiveSkill:
    """链式合并：越细追加、同名节覆盖、disable 剔除父级条目。"""
    disabled: list[str] = []
    for skill in chain:
        disabled.extend(skill.disable)

    def _filter(items: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(i for i in items if not any(d and d in i for d in disabled))

    return EffectiveSkill(
        chain=chain,
        body=_merge_body(chain),
        requirements=_filter(_collect(chain, "requirements")),
        guardrails=_filter(_collect(chain, "guardrails")),
        forbidden=_filter(_collect(chain, "forbidden")),
        requires=_collect(chain, "requires"),
        calc_refs=_collect(chain, "calc_refs"),
        examples=_collect(chain, "examples"),
        missing=not any(s.scope != "global" for s in chain),
    )


# ---------------------------------------------------------------------- 装载


class SkillStore:
    """模板库 + 工法覆盖目录（两者同构，后者 layer=1 覆盖同路径）。"""

    def __init__(self, skills: list[Skill]) -> None:
        self._skills = skills

    def __len__(self) -> int:
        return len(self._skills)

    @property
    def skills(self) -> tuple[Skill, ...]:
        return tuple(self._skills)

    @classmethod
    def load(cls, root: Path, template: str, procedure: str | None = None) -> SkillStore:
        skills: list[Skill] = []
        skills.extend(cls._scan(root / template, layer=0))
        if procedure:
            skills.extend(cls._scan(root / "procedures" / procedure, layer=1))
        skills.sort(key=lambda s: (s.layer, s.scope_path))
        return cls(skills)

    @staticmethod
    def _scan(base: Path, layer: int) -> list[Skill]:
        if not base.is_dir():
            return []
        found: list[Skill] = []
        for path in sorted(base.rglob("*.md")):
            scope_path = path.relative_to(base).with_suffix("").as_posix()
            meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
            if not meta and not body:
                continue
            found.append(Skill(scope_path=scope_path, layer=layer, meta=meta, body=body))
        return found

    def resolve(self, chapter_title: str, headings: tuple[str, ...] = ()) -> EffectiveSkill:
        """global → 章 skill → 各节 skill（按 headings 顺序），override 层优先。"""
        globals_ = [s for s in self._skills if s.scope == "global"]
        chain: list[Skill] = list(globals_)
        chapters = [s for s in self._skills if s.scope == "chapter"]
        best = self._best(chapters, chapter_title)
        if best:
            chain.append(best)
        sections = [s for s in self._skills if s.scope == "section"]
        for heading in headings:
            hit = self._best(sections, heading)
            if hit and all(s.scope_path != hit.scope_path for s in chain):
                chain.append(hit)
        return merge_skills(tuple(chain))

    @staticmethod
    def _best(candidates: list[Skill], title: str) -> Skill | None:
        scored = [(s.score(title), s.layer, s) for s in candidates]
        scored = [item for item in scored if item[0] > 0]
        if not scored:
            return None
        scored.sort(key=lambda item: (item[0], item[1]))
        return scored[-1][2]


# ---------------------------------------------------------------------- 渲染


def _plain_title(text: str) -> str:
    """去编号前缀与空白，用于大纲标题与章节标题的弱匹配。"""
    stripped = _INDEX_PREFIX.sub("", (text or "").strip())
    return _SPACES.sub("", stripped)


def outline_sections(outline_md: str, chapter_title: str) -> tuple[str, ...]:
    """取大纲中该章下的子标题——节级/工序级 skill 的匹配输入。"""
    target = _plain_title(chapter_title)
    if not target:
        return ()
    start_level: int | None = None
    found: list[str] = []
    for line in (outline_md or "").splitlines():
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if not match:
            continue
        level, text = len(match.group(1)), match.group(2)
        if start_level is None:
            if target in _plain_title(text):
                start_level = level
            continue
        if level <= start_level:
            break
        found.append(text)
    return tuple(found)


def chapter_titles_from_outline(outline_md: str) -> list[str]:
    """尚无章节时的兜底：取大纲的二级标题作为章标题。"""
    titles: list[str] = []
    for line in (outline_md or "").splitlines():
        match = re.match(r"^##\s+(.+?)\s*$", line)
        if match:
            titles.append(match.group(1))
    return titles


def build_coverage(store: SkillStore, outline_md: str,
                   chapter_titles: list[str]) -> list[dict]:
    """逐章/逐节给出 skill 命中情况（UI 覆盖度用的只读视图）。"""
    rows: list[dict] = []
    for title in chapter_titles:
        headings = outline_sections(outline_md, title)
        effective = store.resolve(title, headings)
        chapter_path = next(
            (p for p in effective.matched_paths if "/" not in p), None)
        sections: list[dict] = []
        for heading in headings:
            sub = store.resolve(title, (heading,))
            hit = tuple(p for p in sub.matched_paths if "/" in p)
            sections.append({
                "title": heading,
                "matched": hit[-1] if hit else None,
                "layers": len(hit),
                "missing": not hit,
            })
        rows.append({
            "title": title,
            "matched": chapter_path,
            "layers": effective.layers,
            "missing": effective.missing,
            "sections": sections,
        })
    return rows


def render_skill_block(skill: EffectiveSkill, budget: int = 2000) -> str:
    """写作提示词用的有效 skill 摘要；超预算先丢范例、再截断正文。"""
    if not skill.chain and not skill.body:
        return ""
    lines: list[str] = ["【本章写作规范】"]
    if skill.matched_paths:
        lines.append("命中：" + " → ".join(skill.matched_paths))
    if skill.missing:
        lines.append("（本章未定义 skill，使用全局规范；如需约束请补充章级 skill）")
    blocks: list[tuple[str, tuple[str, ...]]] = [
        ("要求", skill.requirements),
        ("必备数据", skill.requires),
        ("必须引用计算项", skill.calc_refs),
        ("自检项", skill.guardrails),
        ("禁用", skill.forbidden),
    ]
    for label, items in blocks:
        if items:
            lines.append(f"{label}：")
            lines.extend(f"- {item}" for item in items)
    if skill.body:
        lines.append("写作要点：")
        lines.append(skill.body)
    if skill.examples:
        lines.append("范例：")
        lines.extend(f"- {item}" for item in skill.examples)

    text = "\n".join(lines)
    if len(text) <= budget:
        return text
    # 先丢范例（保留硬规则）
    text = "\n".join(lines[: len(lines) - len(skill.examples) - (1 if skill.examples else 0)])
    if len(text) <= budget:
        return text + "\n（范例已按预算省略）"
    return text[:budget] + "\n（已按预算截断）"
