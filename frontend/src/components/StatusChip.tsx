import type { ReactNode } from 'react'
import type { ChapterStatus, ParseStatus, Stage } from '../types'
import { STAGE_LABEL, STAGE_ORDER } from '../types'

/** 阶段徽标：编号 + 中文阶段名（图纸上的"工序"标注） */
export function StageBadge({ stage }: { stage: Stage }) {
  const no = String(STAGE_ORDER.indexOf(stage) + 1).padStart(2, '0')
  return (
    <span className="stagebadge">
      <span className="stagebadge__no">{no}</span>
      {STAGE_LABEL[stage]}
    </span>
  )
}

const CHAPTER_CHIP: Record<ChapterStatus, { cls: string; text: string }> = {
  pending: { cls: 'chip--pending', text: '未生成' },
  writing: { cls: 'chip--writing', text: '生成中' },
  awaiting_confirm: { cls: 'chip--awaiting', text: '待确认' },
  confirmed: { cls: 'chip--confirmed', text: '已确认' },
  stale: { cls: 'chip--stale', text: '参数已变更' },
  failed: { cls: 'chip--failed', text: '生成失败' },
}

export function ChapterStatusChip({ status }: { status: ChapterStatus }) {
  const s = CHAPTER_CHIP[status]
  return <span className={`chip ${s.cls}`}>{s.text}</span>
}

const PARSE_CHIP: Record<ParseStatus, { cls: string; text: string }> = {
  pending: { cls: 'chip--neutral', text: '排队中' },
  uploaded: { cls: 'chip--writing', text: '已上传' },
  submitted: { cls: 'chip--writing', text: '已提交' },
  parsing: { cls: 'chip--writing', text: '解析中' },
  completed: { cls: 'chip--confirmed', text: '已解析' },
  failed: { cls: 'chip--failed', text: '解析失败' },
}

export function ParseStatusChip({ status }: { status: ParseStatus }) {
  const s = PARSE_CHIP[status]
  return <span className={`chip ${s.cls}`}>{s.text}</span>
}

/** 小节标题：`01 — 资料清单` 形式，编号用朱红 */
export function SectionHead({
  no,
  title,
  meta,
}: {
  no: string
  title: string
  meta?: ReactNode
}) {
  return (
    <div className="sec__head">
      <div className="sec__title">
        <b>{no}</b>
        {title}
      </div>
      {meta ? <div className="sec__meta">{meta}</div> : null}
    </div>
  )
}
