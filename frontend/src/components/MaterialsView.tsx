import { useEffect, useState } from 'react'
import { api } from '../api'
import { errorText } from '../api/error'
import type { FileItem } from '../types'
import { CATEGORY_LABEL } from '../types'
import { MarkdownView } from './MarkdownView'
import { ParseStatusChip } from './StatusChip'
import { TemplateNotice } from './TemplateNotice'

interface Props {
  pid: string
  files: FileItem[]
  focusFileId: string | null
  onFocusHandled: () => void
}

const CATS: FileItem['category'][] = ['project_material', 'template', 'exemplar']

/** 资料清单 + 解析产物 Markdown 预览（params 之前的主视图，§7.2/§7.4） */
export function MaterialsView({ pid, files, focusFileId, onFocusHandled }: Props) {
  const [selected, setSelected] = useState<string | null>(null)
  const [md, setMd] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const target = focusFileId ?? selected ?? files.find((f) => f.parse_status === 'completed')?.id ?? null

  useEffect(() => {
    if (focusFileId) onFocusHandled()
  }, [focusFileId, onFocusHandled])

  useEffect(() => {
    if (!target) {
      setMd(null)
      return
    }
    setLoading(true)
    setError(null)
    api
      .fileMarkdown(pid, target)
      .then((text) => setMd(text))
      .catch((e) => {
        setMd(null)
        setError(errorText(e))
      })
      .finally(() => setLoading(false))
  }, [pid, target])

  const current = files.find((f) => f.id === target) ?? null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
      <TemplateNotice files={files} />

      <div>
        <div className="preview__head">
          <div className="sec__title" style={{ fontSize: 11 }}>
            <b>资料清单</b> SOURCE FILES
          </div>
          <div className="sec__meta">{files.length} 份 · 点击查看解析产物</div>
        </div>
        {files.length === 0 ? (
          <div className="blank">尚未上传资料</div>
        ) : (
          CATS.map((cat) => {
            const items = files.filter((f) => f.category === cat)
            if (items.length === 0) return null
            return (
              <div key={cat} style={{ marginBottom: 16 }}>
                <div className="label" style={{ marginBottom: 6 }}>
                  {CATEGORY_LABEL[cat]}
                </div>
                <div className="files">
                  {items.map((f) => (
                    <button
                      key={f.id}
                      className="file"
                      style={{
                        border: 0,
                        background: f.id === target ? 'rgba(191,58,37,0.06)' : 'transparent',
                        textAlign: 'left',
                        cursor: 'pointer',
                        paddingLeft: f.id === target ? 8 : 0,
                        boxShadow: f.id === target ? 'inset 2px 0 0 var(--accent)' : 'none',
                      }}
                      onClick={() => setSelected(f.id)}
                    >
                      <div className="file__row">
                        <span className="file__name">{f.original_filename}</span>
                        <ParseStatusChip status={f.parse_status} />
                      </div>
                      <div className="file__meta">
                        <span className="num">{(f.file_size / 1024 / 1024).toFixed(1)} MB</span>
                        {f.parse_status === 'completed' ? (
                          <>
                            <span>{f.chunk_count} 块</span>
                            <span>{f.image_count} 图</span>
                          </>
                        ) : null}
                      </div>
                      {f.parse_status === 'failed' && f.parse_error_message ? (
                        <div className="file__err">
                          {f.parse_error_code} · {f.parse_error_message}
                        </div>
                      ) : null}
                    </button>
                  ))}
                </div>
              </div>
            )
          })
        )}
      </div>

      <div className="preview reveal">
        <div className="preview__head">
          <div className="sec__title" style={{ fontSize: 11 }}>
            <b>解析产物</b> MARKDOWN
          </div>
          <div className="sec__meta">{current?.original_filename ?? '未选择文件'}</div>
        </div>
        {loading ? (
          <div className="blank">读取中…</div>
        ) : error ? (
          <div className="notice notice--warn">{error}</div>
        ) : md ? (
          <MarkdownView content={md} />
        ) : (
          <div className="blank">选择左侧已解析文件以查看内容</div>
        )}
        {current && current.parse_status !== 'completed' ? (
          <div className="notice" style={{ marginTop: 14 }}>
            该文件解析尚未完成，markdown 暂不可用（GET /files/{'{fid}'}/markdown → 409
            parse_not_completed）。
          </div>
        ) : null}
      </div>
    </div>
  )
}
