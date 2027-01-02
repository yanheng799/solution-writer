import { useState } from 'react'
import { Modal } from 'antd'
import { api } from '../api'
import { ApiError, errorText } from '../api/error'
import type { ParamsPayload } from '../types'
import { SectionHead } from '../components/StatusChip'

interface Props {
  pid: string
  params: ParamsPayload | null
  refresh: () => void
  notify: (msg: string) => void
}

/** 阶段面板 · params_pending（§7.3）：计数 / 冲突 / 截断 + 一键采纳 + 确认清单 */
export function ParamsPanel({ pid, params, refresh, notify }: Props) {
  const [busy, setBusy] = useState(false)
  const [zeroAsk, setZeroAsk] = useState(false)

  const counts = params?.counts ?? { candidate: 0, confirmed: 0, modified: 0, rejected: 0 }
  const injectable = counts.confirmed + counts.modified

  const confirm = async (ack: boolean) => {
    setBusy(true)
    try {
      await api.confirmParams(pid, ack)
      setZeroAsk(false)
      notify('参数已确认，阶段推进至大纲')
      refresh()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'params_empty') setZeroAsk(true)
      else notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="sec">
      <SectionHead
        no="02"
        title="参数确认"
        meta={params ? `冲突组 ${params.conflict_group_count}` : '—'}
      />

      <div className="counts">
        {(
          [
            ['candidate', '候选'],
            ['confirmed', '已采纳'],
            ['modified', '已修改'],
            ['rejected', '已拒绝'],
          ] as const
        ).map(([k, label]) => (
          <div className={`count count--${k}`} key={k}>
            <span className="count__n">{counts[k]}</span>
            <span className="count__k">{label}</span>
          </div>
        ))}
      </div>

      {params && params.conflict_group_count > 0 ? (
        <div className="notice notice--warn">
          检测到 <b>{params.conflict_group_count}</b> 组同名同单位的冲突取值，右栏参数表格已按组高亮，
          请逐条裁决后确认。
        </div>
      ) : null}

      {params && params.truncated > 0 ? (
        <div className="notice">
          上次抽取因长度上限丢弃 <b>{params.truncated}</b> 条候选。
        </div>
      ) : null}

      {counts.candidate > 0 ? (
        <div className="notice">
          仍有 <b>{counts.candidate}</b> 条候选未裁决——确认清单会被后端以 409
          <code>params_pending_items</code> 拒绝。
        </div>
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
        <button
          className="btn btn--sm btn--quiet"
          disabled={busy}
          onClick={async () => {
            setBusy(true)
            try {
              await api.acceptAll(pid)
              notify('已一键采纳全部候选')
              refresh()
            } catch (e) {
              notify(errorText(e))
            } finally {
              setBusy(false)
            }
          }}
        >
          一键全采纳
        </button>
        <button
          className="btn btn--sm btn--primary"
          disabled={busy}
          onClick={() => void confirm(false)}
        >
          确认清单
        </button>
      </div>

      <div className="sec__note">
        可注入写作上下文的参数 = 已采纳 + 已修改（共 {injectable} 条）。确认后进入大纲阶段。
      </div>

      <Modal
        open={zeroAsk}
        title="0 条可注入参数"
        okText="仍然确认（ack_empty）"
        cancelText="返回调整"
        onOk={() => void confirm(true)}
        onCancel={() => setZeroAsk(false)}
        confirmLoading={busy}
      >
        <p style={{ margin: 0, fontSize: 13, lineHeight: 1.8 }}>
          当前没有可用于写作的参数（confirmed + modified = 0）。后端要求显式
          <code> ack_empty </code>
          才能继续——后续章节将不带参数上下文生成。
        </p>
      </Modal>
    </div>
  )
}
