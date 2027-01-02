import { useState } from 'react'
import type { ReactNode } from 'react'
import { api } from '../api'
import { errorText } from '../api/error'
import type { ParamItem, ParamsPayload } from '../types'

interface Props {
  pid: string
  data: ParamsPayload
  editable: boolean
  refresh: () => void
  notify: (msg: string) => void
  onCite?: (fileId: string) => void
}

const STATUS_TEXT: Record<ParamItem['status'], string> = {
  candidate: '候选',
  confirmed: '已采纳',
  modified: '已修改',
  rejected: '已拒绝',
}

/** 参数表格（§7.4）：按后端排序（同名相邻），冲突组高亮 + 组标签，行内编辑 */
export function ParamTable({ pid, data, editable, refresh, notify, onCite }: Props) {
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ canonical_name: '', value: '', unit: '', note: '' })
  const [busy, setBusy] = useState(false)

  const patch = async (item: ParamItem, body: Parameters<typeof api.patchParam>[2], ok?: string) => {
    setBusy(true)
    try {
      await api.patchParam(pid, item.id, body)
      if (ok) notify(ok)
      refresh()
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const create = async () => {
    if (!form.canonical_name.trim() || !form.value.trim()) {
      notify('参数名与取值不能为空')
      return
    }
    setBusy(true)
    try {
      await api.createParam(pid, form)
      notify('已新增参数（status=modified）')
      setForm({ canonical_name: '', value: '', unit: '', note: '' })
      setAdding(false)
      refresh()
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const rows: ReactNode[] = []
  let lastGroup: string | null = null
  const groupCount = new Map<string, number>()
  data.items.forEach((i) => {
    if (i.conflict_group) groupCount.set(i.conflict_group, (groupCount.get(i.conflict_group) ?? 0) + 1)
  })

  data.items.forEach((item) => {
    if (item.conflict_group && item.conflict_group !== lastGroup) {
      lastGroup = item.conflict_group
      rows.push(
        <tr className="ptable__group" key={`g_${item.conflict_group}`}>
          <td colSpan={6}>
            冲突组 · {item.conflict_group} · {groupCount.get(item.conflict_group)} 条取值待裁决
          </td>
        </tr>,
      )
    } else if (!item.conflict_group) {
      lastGroup = null
    }
    rows.push(
      <tr
        className={[
          'ptable__row',
          item.conflict_group ? 'ptable__row--conflict' : '',
          item.status === 'rejected' ? 'ptable__row--rejected' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        key={item.id}
      >
        <td>
          <span className={`chip chip--${item.status === 'candidate' ? 'awaiting' : item.status === 'confirmed' ? 'confirmed' : item.status === 'modified' ? 'writing' : 'neutral'}`}>
            {STATUS_TEXT[item.status]}
          </span>
        </td>
        <td>
          <span className="ptable__name">{item.canonical_name}</span>
          {item.note ? <span className="ptable__orig">{item.note}</span> : null}
        </td>
        <td style={{ width: 130 }}>
          {editable ? (
            <input
              className="cell-input"
              key={`v_${item.id}_${item.updated_at}`}
              defaultValue={item.value}
              onBlur={(e) => {
                const v = e.target.value.trim()
                if (v && v !== item.value) void patch(item, { value: v })
              }}
            />
          ) : (
            <span className="num">{item.value}</span>
          )}
          {item.original_value !== null ? (
            <span className="ptable__orig">原值 {item.original_value}</span>
          ) : null}
        </td>
        <td style={{ width: 84 }}>
          {editable ? (
            <input
              className="cell-input cell-input--sm"
              key={`u_${item.id}_${item.updated_at}`}
              defaultValue={item.unit}
              onBlur={(e) => {
                if (e.target.value !== item.unit) void patch(item, { unit: e.target.value })
              }}
            />
          ) : (
            item.unit || '—'
          )}
        </td>
        <td>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {item.citations.length === 0 ? (
              <span className="cite" style={{ cursor: 'default', borderBottom: 0 }}>
                无引用
              </span>
            ) : (
              item.citations.map((c, i) => (
                <button
                  className="cite"
                  key={i}
                  onClick={() => c.file_id && onCite?.(c.file_id)}
                  title={c.quote ?? '打开资料来源'}
                >
                  {c.file_name ?? '资料'}
                  {c.page_no ? ` · P.${c.page_no}` : ''}
                </button>
              ))
            )}
          </div>
        </td>
        <td style={{ width: 150 }}>
          <div className="rowacts">
            {item.status !== 'confirmed' ? (
              <button disabled={busy || !editable} onClick={() => void patch(item, { status: 'confirmed' }, '已采纳')}>
                采纳
              </button>
            ) : null}
            {item.status !== 'rejected' ? (
              <button disabled={busy || !editable} onClick={() => void patch(item, { status: 'rejected' }, '已拒绝')}>
                拒绝
              </button>
            ) : null}
            {item.status === 'confirmed' || item.status === 'modified' ? (
              <button disabled={busy || !editable} onClick={() => void patch(item, { status: 'candidate' }, '已反悔，退回候选')}>
                反悔
              </button>
            ) : null}
            {item.status === 'rejected' ? (
              <button disabled={busy || !editable} onClick={() => void patch(item, { status: 'candidate' }, '已恢复为候选')}>
                恢复
              </button>
            ) : null}
          </div>
        </td>
      </tr>,
    )
  })

  return (
    <div>
      <div className="preview__head">
        <div>
          <div className="sec__title" style={{ fontSize: 11 }}>
            <b>参数清单</b> PARAMETER SCHEDULE
          </div>
          <div className="sec__meta" style={{ marginTop: 6 }}>
            共 {data.items.length} 条 · 冲突组 {data.conflict_group_count} · 候选{' '}
            {data.counts.candidate} · 已采纳 {data.counts.confirmed} · 已修改 {data.counts.modified} · 已拒绝{' '}
            {data.counts.rejected}
          </div>
        </div>
        <div className="rowacts">
          {editable ? (
            <button className="btn btn--sm btn--quiet" onClick={() => setAdding((v) => !v)}>
              {adding ? '收起新增' : '新增参数'}
            </button>
          ) : null}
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
        </div>
      </div>

      {adding ? (
        <div className="upl" style={{ marginBottom: 14 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr 0.7fr 1.4fr', gap: 8 }}>
            <input
              className="input"
              placeholder="参数名（如 机房面积）"
              value={form.canonical_name}
              onChange={(e) => setForm({ ...form, canonical_name: e.target.value })}
            />
            <input
              className="input"
              placeholder="取值"
              value={form.value}
              onChange={(e) => setForm({ ...form, value: e.target.value })}
            />
            <input
              className="input"
              placeholder="单位"
              value={form.unit}
              onChange={(e) => setForm({ ...form, unit: e.target.value })}
            />
            <input
              className="input"
              placeholder="备注"
              value={form.note}
              onChange={(e) => setForm({ ...form, note: e.target.value })}
            />
          </div>
          <div className="rowacts" style={{ justifyContent: 'flex-end' }}>
            <button className="btn btn--sm btn--primary" disabled={busy} onClick={() => void create()}>
              添加
            </button>
          </div>
        </div>
      ) : null}

      {data.truncated > 0 ? (
        <div className="notice notice--warn" style={{ marginBottom: 12 }}>
          本次抽取因长度限制丢弃 <b>{data.truncated}</b> 条候选（截断提示，可重新抽取或手工补录）。
        </div>
      ) : null}

      <table className="ptable">
        <thead>
          <tr>
            <th style={{ width: 70 }}>状态</th>
            <th>参数名</th>
            <th>取值</th>
            <th>单位</th>
            <th>来源</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {rows.length > 0 ? (
            rows
          ) : (
            <tr>
              <td colSpan={6}>
                <div className="blank">暂无参数 · 先上传资料并执行参数抽取</div>
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
