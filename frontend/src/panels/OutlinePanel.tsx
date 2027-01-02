import { useState } from 'react'
import { api } from '../api'
import { ApiError, errorText } from '../api/error'
import type { FileItem, Outline, SkillCoverage } from '../types'
import { SectionHead } from '../components/StatusChip'
import { TemplateNotice } from '../components/TemplateNotice'

interface Props {
  pid: string
  outline: Outline | null
  files: FileItem[]
  skills: SkillCoverage | null
  refresh: () => void
  notify: (msg: string) => void
}

/** 阶段面板 · outline_pending（§7.3）：生成 / 版本 / 确认（409 展示冲突章） */
export function OutlinePanel({ pid, outline, files, skills, refresh, notify }: Props) {
  const [busy, setBusy] = useState(false)
  const [conflict, setConflict] = useState<string | null>(null)

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true)
    setConflict(null)
    try {
      await fn()
      notify(ok)
      refresh()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'outline_conflict') setConflict(e.message)
      else notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="sec">
      <SectionHead
        no="03"
        title="大纲"
        meta={outline ? `v${outline.version} · ${outline.status === 'confirmed' ? '已确认' : '草稿'}` : '未生成'}
      />

      <button
        className="btn btn--sm btn--block"
        disabled={busy}
        onClick={() => void act(() => api.generateOutline(pid), '大纲生成已提交')}
      >
        {outline ? '重新生成大纲' : '生成大纲'}
      </button>

      <button
        className="btn btn--sm btn--primary btn--block"
        disabled={busy || !outline}
        onClick={() => void act(() => api.confirmOutline(pid), '大纲已确认，章节已落地并进入写作')}
      >
        确认大纲
      </button>

      {conflict ? (
        <div className="notice notice--danger">
          <b>409 outline_conflict</b>
          <div style={{ marginTop: 4 }}>{conflict}</div>
        </div>
      ) : null}

      {skills?.enabled ? (
        <div className="sec__block">
          <div className="label">
            SKILL · {skills.template}
            {skills.procedure ? ` / ${skills.procedure}` : ''}
          </div>
          <div className="skill-stat">
            章级命中 {skills.items.filter((i) => !i.missing).length}/{skills.items.length}
            {' · '}节级命中{' '}
            {skills.items.reduce((n, i) => n + i.sections.filter((s) => !s.missing).length, 0)}
            /{skills.items.reduce((n, i) => n + i.sections.length, 0)}
          </div>
          {skills.items.some((i) => i.missing) ? (
            <div className="sec__note">
              未覆盖：{skills.items.filter((i) => i.missing).map((i) => i.title).join('、')}
              （继承全局规范）
            </div>
          ) : null}
          <div className="skill-list">
            {skills.items
              .filter((i) => !i.missing)
              .map((i) => (
                <div className="skill-row" key={i.title}>
                  <span className="skill-row__title">{i.title}</span>
                  <span className="skill-row__path num">{i.matched}</span>
                  {i.sections.length > 0 ? (
                    <span className="skill-row__secs num">
                      节 {i.sections.filter((s) => !s.missing).length}/{i.sections.length}
                    </span>
                  ) : null}
                </div>
              ))}
          </div>
        </div>
      ) : null}

      <TemplateNotice files={files} />

      <div className="sec__note">
        确认后按二级标题落库为章节，同一标题文本视为同一章（保留既有正文）；大纲编辑保存后回到草稿态，需重新确认。
      </div>
    </div>
  )
}
