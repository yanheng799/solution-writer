import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { errorText } from '../api/error'
import { MarkdownView } from './MarkdownView'

interface Props {
  pid: string
  projectName: string
  chapterCount: number
  resolveImage: (src: string) => string
  onImage: (imgId: string) => void
}

/** 全文预览（§7.4）：GET /document；409 时展示未确认章清单 */
export function FullDocView({ pid, projectName, chapterCount, resolveImage, onImage }: Props) {
  const [md, setMd] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setMd(await api.getDocument(pid))
    } catch (e) {
      setMd(null)
      setError(errorText(e))
    } finally {
      setLoading(false)
    }
  }, [pid])

  useEffect(() => {
    void load()
  }, [load])

  if (loading) return <div className="blank">正在拼装全文…</div>

  if (error) {
    return (
      <div className="notice notice--danger">
        <b>全文不可用</b>
        <div style={{ marginTop: 6 }}>{error}</div>
        <div className="rowacts" style={{ marginTop: 8 }}>
          <button className="btn btn--sm btn--quiet" onClick={() => void load()}>
            重新请求
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="fulldoc reveal">
      <div className="fulldoc__head">
        <div className="fulldoc__title">{projectName}</div>
        <div className="fulldoc__meta">
          <span>技术方案 · 全文预览</span>
          <span>{chapterCount} 章 · 全部已确认</span>
          <span>GET /api/projects/{pid}/document</span>
        </div>
      </div>
      <MarkdownView
        content={(md ?? '').replace(/^#\s+.*\n?/, '')}
        resolveImage={resolveImage}
        onImageClick={onImage}
      />
      <div style={{ marginTop: 28, borderTop: '1px solid var(--rule)', paddingTop: 12 }}>
        <div className="label">渲染预览 · 导出按「封面 + 正文 + 计算书 + 附表 + 附件」四段式装配</div>
      </div>
    </div>
  )
}
