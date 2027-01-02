import { useState } from 'react'
import { Tooltip } from 'antd'
import { api } from '../api'
import { errorText } from '../api/error'
import type { ChapterDetail, SkillChapterCoverage } from '../types'
import { MarkdownView } from './MarkdownView'
import { ChapterStatusChip } from './StatusChip'

interface Props {
  pid: string
  detail: ChapterDetail
  /** chapter.delta 累积缓冲（writing 态实时渲染） */
  streamText?: string
  delay: number
  /** 章节 skill 命中（章级）：未命中显示"无 skill"，null 表示未启用 */
  skill?: SkillChapterCoverage | null
  refresh: () => void
  notify: (msg: string) => void
  onImage: (imgId: string) => void
  resolveImage: (src: string) => string
}

const SEV_LABEL: Record<string, string> = { high: '高', medium: '中', low: '低' }

/** 章节卡片：六态（pending/writing/awaiting_confirm/confirmed/stale/failed）+ 图片入口 */
export function ChapterCard({
  pid,
  detail,
  streamText,
  delay,
  skill,
  refresh,
  notify,
  onImage,
  resolveImage,
}: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(detail.content_md)
  const [rewriteOpen, setRewriteOpen] = useState(false)
  const [instruction, setInstruction] = useState('')
  const [issuesOpen, setIssuesOpen] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [busy, setBusy] = useState(false)

  const { status } = detail
  const issues = detail.reviews.at(-1)?.issues ?? []
  const body = streamText !== undefined ? streamText : detail.content_md
  const wordCount =
    status === 'writing' && streamText !== undefined
      ? streamText.replace(/\s/g, '').length
      : detail.word_count

  const run = async (fn: () => Promise<unknown>, okMsg?: string) => {
    setBusy(true)
    try {
      await fn()
      if (okMsg) notify(okMsg)
      refresh()
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const generate = (rewrite?: string) =>
    run(
      () =>
        api.generateChapter(pid, detail.id, {
          rewrite_instruction: rewrite ?? null,
          target_chars: detail.target_chars ?? null,
        }),
      rewrite ? '已提交重写请求' : '已提交生成请求',
    )

  const confirm = (content: string | null) =>
    run(async () => {
      await api.confirmChapter(pid, detail.id, content)
      setEditing(false)
    }, '章节已确认')

  const actions = (() => {
    if (editing) {
      return (
        <>
          <button className="btn btn--sm btn--accent" disabled={busy} onClick={() => confirm(draft)}>
            保存并确认
          </button>
          <button className="btn btn--sm btn--quiet" onClick={() => setEditing(false)}>
            取消
          </button>
        </>
      )
    }
    switch (status) {
      case 'pending':
        return (
          <button className="btn btn--sm btn--primary" disabled={busy} onClick={() => generate()}>
            生成正文
          </button>
        )
      case 'failed':
        return (
          <button className="btn btn--sm btn--primary" disabled={busy} onClick={() => generate()}>
            重试
          </button>
        )
      case 'writing':
        return <span className="chip chip--writing">生成中</span>
      case 'awaiting_confirm':
        return (
          <>
            <button className="btn btn--sm btn--accent" disabled={busy} onClick={() => confirm(null)}>
              通过
            </button>
            <button
              className="btn btn--sm btn--quiet"
              onClick={() => {
                setDraft(detail.content_md)
                setEditing(true)
              }}
            >
              编辑后确认
            </button>
            <button className="btn btn--sm btn--quiet" onClick={() => setRewriteOpen((v) => !v)}>
              意见重写
            </button>
          </>
        )
      case 'stale':
        return (
          <>
            <button className="btn btn--sm btn--primary" disabled={busy} onClick={() => generate()}>
              重写
            </button>
            <button
              className="btn btn--sm btn--quiet"
              disabled={busy}
              onClick={() => run(() => api.recheckChapter(pid, detail.id), '已标记为复核通过')}
            >
              已复核
            </button>
          </>
        )
      case 'confirmed':
        return (
          <>
            <button className="btn btn--sm btn--quiet" onClick={() => setExpanded((v) => !v)}>
              {expanded ? '收起' : '展开正文'}
            </button>
            <button
              className="btn btn--sm btn--quiet"
              onClick={() => {
                setDraft(detail.content_md)
                setEditing(true)
              }}
            >
              编辑
            </button>
          </>
        )
      default:
        return null
    }
  })()

  return (
    <article
      className={`chapter chapter--${status} reveal`}
      style={{ animationDelay: `${delay}ms` }}
    >
      <header className="chapter__head">
        <div className="chapter__no">{String(detail.order_index).padStart(2, '0')}</div>
        <div>
          <h3 className="chapter__title">{detail.title}</h3>
          <div className="chapter__metaline">
            <ChapterStatusChip status={status} />
            {skill ? (
              skill.missing ? (
                <span className="chip chip--pending chip--plain skill-chip">无 skill</span>
              ) : (
                <span className="chip chip--confirmed chip--plain skill-chip" title="本章写作 skill 命中路径">
                  SKILL {skill.matched}
                  {skill.layers > 1 ? ` · ${skill.layers} 层` : ''}
                </span>
              )
            ) : null}
            <span className="num">{wordCount} 字</span>
            {detail.target_chars ? (
              <Tooltip
                placement="top"
                title={
                  <span style={{ fontFamily: 'var(--font-serif)', fontSize: 12, lineHeight: 1.7 }}>
                    目标字数的推导优先级：章节级指定 → 全局配置 chapter_target_chars →
                    模板正文中位数（clamp 500–4000）→ 默认 2000。当前值由后端
                    resolve_target_chars 给出。
                  </span>
                }
              >
                <span className="qmark">目标 {detail.target_chars}</span>
              </Tooltip>
            ) : null}
            {detail.truncated ? <span className="chip chip--failed chip--plain">输出被截断</span> : null}
            {detail.summary_stale ? <span className="chip chip--awaiting chip--plain">摘要待重算</span> : null}
            {status === 'awaiting_confirm' && issues.length > 0 ? (
              <span>评审 {detail.review_issue_count} 条</span>
            ) : null}
          </div>
        </div>
        <div className="chapter__acts">{actions}</div>
      </header>

      {status === 'stale' && detail.stale_reasons.length > 0 ? (
        <div className="chapter__banner">
          <b>参数变更 · 需重写或复核</b>
          <ul className="reasons">
            {detail.stale_reasons.map((r) => (
              <li key={r.param_id}>
                {r.name}：<s>{r.old_value}</s> → <em>{r.new_value}</em>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {status === 'failed' ? (
        <div className="chapter__banner">
          <b>{detail.error_code ?? 'error'}</b>
          <span>{detail.error_message ?? '生成失败，可重试'}</span>
        </div>
      ) : null}

      {rewriteOpen ? (
        <div className="chapter__banner chapter__banner--info">
          <b>意见重写 · 提交给后端 generate.rewrite_instruction</b>
          <textarea
            className="textarea"
            rows={3}
            value={instruction}
            placeholder="例如：第 3 段补充设备冗余说明，删除与第 4 章重复的拓扑描述。"
            onChange={(e) => setInstruction(e.target.value)}
          />
          <div className="rowacts" style={{ justifyContent: 'flex-end' }}>
            <button
              className="btn btn--sm btn--primary"
              disabled={busy || !instruction.trim()}
              onClick={() => {
                void generate(instruction.trim())
                setRewriteOpen(false)
                setInstruction('')
              }}
            >
              提交重写
            </button>
            <button className="btn btn--sm btn--quiet" onClick={() => setRewriteOpen(false)}>
              取消
            </button>
          </div>
        </div>
      ) : null}

      <div className={`chapter__body ${status === 'confirmed' && !expanded && !editing ? 'chapter__body--collapsed' : ''}`}>
        {editing ? (
          <textarea
            className="textarea chapter__edit"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            spellCheck={false}
          />
        ) : status === 'writing' ? (
          body ? (
            <MarkdownView
              content={body}
              className="streaming"
              resolveImage={resolveImage}
              onImageClick={onImage}
            />
          ) : (
            <div className="chapter__empty">生成中 · 等待首段增量…</div>
          )
        ) : status === 'pending' ? (
          <div className="chapter__empty">
            尚未生成正文
            {detail.outline_note ? ` · 写作要点：${detail.outline_note}` : ''}
          </div>
        ) : status === 'failed' && !body ? (
          <div className="chapter__empty">无正文（生成失败）</div>
        ) : status === 'confirmed' && !expanded ? (
          <div className="chapter__summary">{detail.summary || '（无摘要）'}</div>
        ) : (
          <MarkdownView content={detail.content_md} resolveImage={resolveImage} onImageClick={onImage} />
        )}
      </div>

      {status === 'awaiting_confirm' && issues.length > 0 ? (
        <div className="chapter__issues">
          <button className="issues__head" onClick={() => setIssuesOpen((v) => !v)}>
            <span>{issuesOpen ? '▾' : '▸'}</span>
            评审问题 {issues.length} 条
          </button>
          {issuesOpen
            ? issues.map((it, i) => (
                <div className={`issue issue--${it.severity}`} key={i}>
                  <div className="issue__sev">{SEV_LABEL[it.severity] ?? it.severity}</div>
                  <div>
                    <q>{it.quote}</q>
                    {it.suggestion}
                  </div>
                </div>
              ))
            : null}
        </div>
      ) : null}

      {status === 'confirmed' && expanded && !editing ? (
        <div className="chapter__foot">
          <span className="label">已确认 · 重写不可用（后端 409 chapter_confirmed）</span>
          <span />
        </div>
      ) : null}
    </article>
  )
}
