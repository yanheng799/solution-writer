import { useRef, useState } from 'react'
import { Popconfirm } from 'antd'
import { api } from '../api'
import { errorText } from '../api/error'
import type { FileItem, Stage } from '../types'
import { CATEGORY_LABEL } from '../types'
import { ParseStatusChip, SectionHead } from '../components/StatusChip'
import { TemplateNotice } from '../components/TemplateNotice'

interface Props {
  pid: string
  stage: Stage
  files: FileItem[]
  refresh: () => void
  notify: (msg: string) => void
}

const CATS: FileItem['category'][] = ['project_material', 'template', 'exemplar']

/** 阶段面板 · materials（§7.3）：上传三分区 + 文件列表 + 「开始参数抽取」 */
export function FilesPanel({ pid, stage, files, refresh, notify }: Props) {
  const [cat, setCat] = useState<FileItem['category']>('project_material')
  const [busy, setBusy] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const queued = files.filter((f) =>
    ['pending', 'uploaded', 'submitted', 'parsing'].includes(f.parse_status),
  ).length
  const completed = files.filter((f) => f.parse_status === 'completed').length

  const upload = async (list: FileList) => {
    setBusy(true)
    try {
      for (const file of Array.from(list)) {
        await api.uploadFile(pid, file, cat)
      }
      notify(`已上传 ${list.length} 份（${CATEGORY_LABEL[cat]}），解析进度由 SSE 推送`)
      refresh()
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="sec">
      <SectionHead no="01" title="资料上传" meta={`${files.length} 份 / 已解析 ${completed}`} />

      <div className="upl">
        <div className="catpick">
          {CATS.map((c) => (
            <button
              key={c}
              className={`cat ${cat === c ? 'cat--on' : ''}`}
              onClick={() => setCat(c)}
              type="button"
            >
              {CATEGORY_LABEL[c]}
            </button>
          ))}
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,.doc,.docx,.ppt,.pptx,.jpg,.jpeg,.png"
          style={{ display: 'none' }}
          onChange={(e) => {
            if (e.target.files?.length) void upload(e.target.files)
            e.target.value = ''
          }}
        />
        <button
          className="btn btn--sm btn--block"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
        >
          {busy ? '上传中…' : `上传到「${CATEGORY_LABEL[cat]}」`}
        </button>
        <div className="label" style={{ justifyContent: 'center' }}>
          PDF · DOC · DOCX · PPT · PPTX · 图片
        </div>
      </div>

      {queued > 0 ? (
        <div className="notice">
          有 <b>{queued}</b> 份文件解析中（含排队中），状态由 SSE <code>file.*</code> 驱动刷新。
        </div>
      ) : null}

      <div className="files">
        {files.length === 0 ? <div className="blank">尚无文件</div> : null}
        {files.map((f) => (
          <div className="file" key={f.id}>
            <div className="file__row">
              <span className="file__name" title={f.original_filename}>
                {f.original_filename}
              </span>
              <ParseStatusChip status={f.parse_status} />
            </div>
            <div className="file__row">
              <div className="file__meta">
                <span>{CATEGORY_LABEL[f.category]}</span>
                <span className="num">{(f.file_size / 1024 / 1024).toFixed(1)}MB</span>
                {f.parse_status === 'completed' ? <span>{f.chunk_count} 块</span> : null}
              </div>
              <div className="file__acts">
                {f.parse_status === 'failed' ? (
                  <button
                    onClick={async () => {
                      try {
                        await api.reparseFile(pid, f.id)
                        notify('已提交重新解析')
                        refresh()
                      } catch (e) {
                        notify(errorText(e))
                      }
                    }}
                  >
                    重新解析
                  </button>
                ) : null}
                <Popconfirm
                  title="删除该文件？"
                  description="解析产物一并删除，不可恢复"
                  okText="删除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={async () => {
                    try {
                      await api.deleteFile(pid, f.id)
                      notify('文件已删除')
                      refresh()
                    } catch (e) {
                      notify(errorText(e))
                    }
                  }}
                >
                  <button>删除</button>
                </Popconfirm>
              </div>
            </div>
            {f.parse_status === 'failed' && f.parse_error_message ? (
              <div className="file__err">
                {f.parse_error_code} · {f.parse_error_message}
              </div>
            ) : null}
          </div>
        ))}
      </div>

      <TemplateNotice files={files} />

      <button
        className="btn btn--sm btn--primary btn--block"
        disabled={busy || completed === 0}
        onClick={async () => {
          setBusy(true)
          try {
            await api.extractParams(pid)
            notify('参数抽取已提交（SSE params.extract.* 推送进度）')
            refresh()
          } catch (e) {
            notify(errorText(e))
          } finally {
            setBusy(false)
          }
        }}
      >
        开始参数抽取
      </button>
      {stage !== 'materials' ? (
        <div className="sec__note">
          阶段已进入 <b>{stage}</b>，抽取入口仅在 materials 阶段可重复触发。
        </div>
      ) : null}
    </div>
  )
}
