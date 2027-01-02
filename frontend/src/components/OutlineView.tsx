import { useEffect, useState } from 'react'
import { api } from '../api'
import { ApiError, errorText } from '../api/error'
import type { Outline, Stage } from '../types'
import { MarkdownView } from './MarkdownView'

interface Props {
  pid: string
  outline: Outline | null
  stage: Stage
  refresh: () => void
  notify: (msg: string) => void
}

/** 大纲视图（§7.4）：渲染态 ⇄ 编辑态；保存回 draft 需重新确认；确认 409 展示冲突章 */
export function OutlineView({ pid, outline, stage, refresh, notify }: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(outline?.content_md ?? '')
  const [busy, setBusy] = useState(false)
  const [conflict, setConflict] = useState<string | null>(null)

  useEffect(() => {
    setDraft(outline?.content_md ?? '')
  }, [outline?.content_md, outline?.version])

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setBusy(true)
    setConflict(null)
    try {
      await fn()
      if (ok) notify(ok)
      refresh()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'outline_conflict') setConflict(e.message)
      else notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const canGenerate = stage === 'outline_pending'

  return (
    <div className="preview">
      <div className="preview__head">
        <div>
          <div className="sec__title" style={{ fontSize: 11 }}>
            <b>大纲</b> OUTLINE
          </div>
          <div className="sec__meta" style={{ marginTop: 6 }}>
            {outline
              ? `版本 v${outline.version} · ${outline.status === 'confirmed' ? '已确认' : '草稿（需重新确认）'} · 更新 ${outline.updated_at.slice(0, 16).replace('T', ' ')}`
              : '尚无大纲'}
          </div>
        </div>
        <div className="rowacts">
          {outline ? (
            <button
              className="btn btn--sm btn--quiet"
              onClick={() => {
                setDraft(outline.content_md)
                setEditing((v) => !v)
              }}
            >
              {editing ? '退出编辑' : '编辑大纲'}
            </button>
          ) : null}
          {canGenerate ? (
            <button
              className="btn btn--sm btn--quiet"
              disabled={busy}
              onClick={() => void run(() => api.generateOutline(pid), '大纲生成已提交')}
            >
              {outline ? '重新生成' : '生成大纲'}
            </button>
          ) : null}
          {outline ? (
            <button
              className="btn btn--sm btn--accent"
              disabled={busy}
              onClick={() => void run(() => api.confirmOutline(pid), '大纲已确认，章节已落地')}
            >
              确认大纲
            </button>
          ) : null}
        </div>
      </div>

      {conflict ? (
        <div className="notice notice--danger" style={{ marginBottom: 14 }}>
          <b>409 outline_conflict</b>：{conflict}
          <div style={{ marginTop: 6 }}>
            请在编辑态调整大纲后重试——已确认章节不会被静默删除。
          </div>
        </div>
      ) : null}

      {!outline ? (
        <div className="blank">尚无大纲 · 点击「生成大纲」调用 POST /outline/generate</div>
      ) : editing ? (
        <div>
          <textarea
            className="textarea"
            rows={20}
            value={draft}
            spellCheck={false}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="rowacts" style={{ justifyContent: 'flex-end', marginTop: 10 }}>
            <button className="btn btn--sm btn--quiet" onClick={() => setEditing(false)}>
              取消
            </button>
            <button
              className="btn btn--sm btn--primary"
              disabled={busy}
              onClick={() =>
                void run(() => api.saveOutline(pid, draft), '已保存 · 大纲回到草稿态，需重新确认')
              }
            >
              保存（回草稿）
            </button>
          </div>
        </div>
      ) : (
        <MarkdownView content={outline.content_md} />
      )}
    </div>
  )
}
