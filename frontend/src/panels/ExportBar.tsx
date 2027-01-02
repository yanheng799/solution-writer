import { useState } from 'react'
import { api } from '../api'
import { errorText } from '../api/error'
import type { ChapterListItem, Stage } from '../types'

interface Props {
  pid: string
  projectName: string
  stage: Stage
  chapters: ChapterListItem[]
  notify: (msg: string) => void
}

/** 导出条（§7.3）：门禁与 GET /document 一致，fetch+blob 以解析 409 message */
export function ExportBar({ pid, projectName, stage, chapters, notify }: Props) {
  const [busy, setBusy] = useState(false)
  const unconfirmed = chapters.filter((c) => c.status !== 'confirmed')
  const ready = chapters.length > 0 && unconfirmed.length === 0
  const stageOk = stage === 'writing' || stage === 'completed'

  const download = async () => {
    setBusy(true)
    try {
      const blob = await api.getDocx(pid)
      if (api.isMock) {
        notify('设计基线（mock）：门禁通过 → GET /export/docx（封面+正文+计算书+附表+附件 四段式）')
        return
      }
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${projectName}.docx`
      a.click()
      URL.revokeObjectURL(url)
      notify('已开始下载 docx')
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="railfoot__box">
      <button
        className={`btn btn--sm btn--block ${ready && stageOk ? 'btn--accent' : 'btn--quiet'}`}
        disabled={busy || !ready || !stageOk}
        title="封面 + 正文 + 计算书 + 附表 + 附件 · 四段式装配"
        onClick={() => void download()}
      >
        {busy ? '导出中…' : '导出 docx'}
      </button>
      <div className="label" style={{ justifyContent: 'space-between' }}>
        <span>EXPORT</span>
        <span className="num">
          {chapters.filter((c) => c.status === 'confirmed').length}/{chapters.length}
        </span>
      </div>
      {!ready ? (
        <div className="sec__note">
          尚有 <b>{unconfirmed.length}</b> 章未确认，导出按钮保持禁用（后端同样 409
          <code> chapters_not_confirmed</code>）。
        </div>
      ) : (
        <div className="sec__note">
          全部章节已确认 · 按「封面 + 正文 + 计算书 + 附表 + 附件」四段式装配导出 docx。
        </div>
      )}
      {stage === 'completed' ? (
        <div className="notice">
          继续编辑（改参数 / 重写章节）会让阶段回落到 <b>writing</b>，需重新确认后才能再次导出。
        </div>
      ) : null}
    </div>
  )
}
