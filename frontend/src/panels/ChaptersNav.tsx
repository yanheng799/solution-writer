import { Popconfirm } from 'antd'
import { api } from '../api'
import { errorText } from '../api/error'
import type { ChapterListItem, RunningInfo } from '../types'
import { SectionHead } from '../components/StatusChip'

interface Props {
  pid: string
  chapters: ChapterListItem[]
  activeId: string | null
  onSelect: (id: string) => void
  running: RunningInfo | null
  refresh: () => void
  notify: (msg: string) => void
}

const DOT: Record<ChapterListItem['status'], string> = {
  pending: 'var(--st-pending)',
  writing: 'var(--st-writing)',
  awaiting_confirm: 'var(--st-awaiting)',
  confirmed: 'var(--st-confirmed)',
  stale: 'var(--st-stale)',
  failed: 'var(--st-failed)',
}

/** 阶段面板 · writing（§7.3）：章节导航 + 在途提示 + 全部标为已复核 */
export function ChaptersNav({ pid, chapters, activeId, onSelect, running, refresh, notify }: Props) {
  const stale = chapters.filter((c) => c.status === 'stale').length
  const confirmed = chapters.filter((c) => c.status === 'confirmed').length
  const runChapter = running?.chapter_id
    ? chapters.find((c) => c.id === running.chapter_id)
    : null

  return (
    <div className="sec">
      <SectionHead
        no="04"
        title="章节导航"
        meta={`${confirmed}/${chapters.length} 已确认`}
      />

      {runChapter ? (
        <div className="notice">
          在途写作：<b>{runChapter.title}</b>
          <div style={{ marginTop: 2, color: 'var(--ink-3)' }}>
            run {running?.run_id} · 增量经 SSE chapter.delta 推送
          </div>
        </div>
      ) : null}

      <div className="nav">
        {chapters.length === 0 ? <div className="blank">暂无章节 · 先确认大纲</div> : null}
        {chapters.map((c) => (
          <button
            key={c.id}
            className={`navrow ${activeId === c.id ? 'navrow--on' : ''}`}
            onClick={() => onSelect(c.id)}
          >
            <span className="navrow__no">{String(c.order_index).padStart(2, '0')}</span>
            <span className="navrow__title" title={c.title}>
              {c.title}
            </span>
            <span className="dot" style={{ background: DOT[c.status] }} />
          </button>
        ))}
      </div>

      {stale > 0 ? (
        <Popconfirm
          title={`将 ${stale} 章标为已复核？`}
          description="批量解除 stale（后端要求 confirm=true），不会重写正文"
          okText="全部标为已复核"
          cancelText="取消"
          onConfirm={async () => {
            try {
              const n = await api.recheckAll(pid)
              notify(`已复核 ${n} 章`)
              refresh()
            } catch (e) {
              notify(errorText(e))
            }
          }}
        >
          <button className="btn btn--sm btn--block" style={{ borderColor: 'var(--st-stale)', color: 'var(--st-stale)' }}>
            全部标为已复核（{stale}）
          </button>
        </Popconfirm>
      ) : null}
    </div>
  )
}
