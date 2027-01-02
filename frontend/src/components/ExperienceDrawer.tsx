import { useEffect, useState } from 'react'
import { Drawer, Tabs } from 'antd'
import { api } from '../api'
import type { ExperienceItem } from '../types'

interface Props {
  pid: string
  open: boolean
  version: number
  onClose: () => void
}

const CAT_TEXT: Record<string, string> = { preference: '偏好', structure: '结构', review: '评审' }
const SRC_TEXT: Record<string, string> = {
  edit: '编辑',
  rewrite: '重写',
  review: '评审',
  template: '模板',
  exemplar: '样例',
}

/** 经验抽屉（§7.4）：两个 tab 只读，展示 category / source / adopt_count */
export function ExperienceDrawer({ pid, open, version, onClose }: Props) {
  const [projectItems, setProjectItems] = useState<ExperienceItem[]>([])
  const [globalItems, setGlobalItems] = useState<ExperienceItem[]>([])
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!open) return
    setLoading(true)
    void Promise.all([api.listExperiences(pid), api.listGlobalExperiences()])
      .then(([a, b]) => {
        setProjectItems(a)
        setGlobalItems(b)
      })
      .finally(() => setLoading(false))
  }, [open, pid, version])

  const list = (items: ExperienceItem[]) =>
    items.length === 0 ? (
      <div className="blank">暂无经验条目</div>
    ) : (
      <div className="exp">
        {items.map((it) => (
          <div className="exp__item" key={it.id}>
            <div className="exp__body">{it.content}</div>
            <div className="exp__meta">
              <span className="chip chip--neutral chip--plain">{CAT_TEXT[it.category] ?? it.category}</span>
              <span className="chip chip--neutral chip--plain">
                {SRC_TEXT[it.source] ?? it.source}
              </span>
              <span className="chip chip--accent chip--plain">采纳 {it.adopt_count} 次</span>
              <span className="label" style={{ marginLeft: 'auto' }}>
                {it.updated_at.slice(0, 10)}
              </span>
            </div>
          </div>
        ))}
      </div>
    )

  return (
    <Drawer open={open} onClose={onClose} width={460} title="写作经验 · 只读">
      <Tabs
        items={[
          {
            key: 'project',
            label: `本项目 (${projectItems.length})`,
            children: loading ? <div className="blank">读取中…</div> : list(projectItems),
          },
          {
            key: 'global',
            label: `全局 (${globalItems.length})`,
            children: loading ? <div className="blank">读取中…</div> : list(globalItems),
          },
        ]}
      />
    </Drawer>
  )
}
