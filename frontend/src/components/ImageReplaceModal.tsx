import { useRef } from 'react'
import { Modal, Popconfirm } from 'antd'
import { api } from '../api'
import { errorText } from '../api/error'
import type { ImageItem } from '../types'

interface Props {
  pid: string
  imgId: string | null
  images: ImageItem[]
  onClose: () => void
  refresh: () => void
  notify: (msg: string) => void
}

/** 图片弹窗（§7.4）：当前图预览 + 上传替换 / 保留 / 删除（二次确认） */
export function ImageReplaceModal({ pid, imgId, images, onClose, refresh, notify }: Props) {
  const fileRef = useRef<HTMLInputElement>(null)
  const img = images.find((i) => i.id === imgId) ?? null
  const src = imgId ? api.resolveImageSrc(`/api/projects/${pid}/images/${imgId}/content`) : ''

  const replace = async (file: File) => {
    if (!imgId) return
    try {
      await api.replaceImage(pid, imgId, file)
      notify('已原位替换图片（章节正文引用零改动）')
      refresh()
      onClose()
    } catch (e) {
      notify(errorText(e))
    }
  }

  const remove = async () => {
    if (!imgId) return
    try {
      await api.deleteImage(pid, imgId)
      notify('图片已软删除，正文引用已同步剔除')
      refresh()
      onClose()
    } catch (e) {
      notify(errorText(e))
    }
  }

  return (
    <Modal
      open={Boolean(imgId)}
      onCancel={onClose}
      footer={null}
      width={560}
      title="图片 · 替换 / 保留 / 删除"
      destroyOnClose
    >
      <div className="imgmodal">
        <div className="imgmodal__frame">
          {img && img.status === 'active' ? (
            <img src={src} alt={img.zip_entry_name} />
          ) : (
            <div className="blank" style={{ border: 0 }}>
              图片不存在或已删除
            </div>
          )}
        </div>

        <div className="imgmodal__meta">
          <div>
            <span>ID</span>
            {img?.id ?? '—'}
          </div>
          <div>
            <span>尺寸</span>
            {img?.width ? `${img.width}×${img.height}` : '—'}
          </div>
          <div>
            <span>来源</span>
            {img?.source === 'user_upload' ? '用户替换' : '解析产物'}
          </div>
          <div>
            <span>页码</span>
            {img?.page_no ? `P.${img.page_no}` : '—'}
          </div>
        </div>

        <div className="notice">
          替换为<b>原位换图</b>：image id 不变，章节 Markdown 引用零改动；删除为<b>软删除</b>并从各章正文剔除引用。
        </div>

        <input
          ref={fileRef}
          type="file"
          accept=".jpg,.jpeg,.png,.gif,.bmp"
          style={{ display: 'none' }}
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) void replace(f)
            e.target.value = ''
          }}
        />

        <div className="imgmodal__acts">
          <button className="btn btn--sm btn--quiet" onClick={onClose}>
            保留（关闭）
          </button>
          <Popconfirm
            title="删除该图片？"
            description="软删除并剔除正文引用，不可在本期恢复"
            okText="确认删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => void remove()}
          >
            <button className="btn btn--sm btn--quiet" style={{ color: 'var(--st-stale)' }}>
              删除
            </button>
          </Popconfirm>
          <button className="btn btn--sm btn--primary" onClick={() => fileRef.current?.click()}>
            上传替换
          </button>
        </div>
      </div>
    </Modal>
  )
}
