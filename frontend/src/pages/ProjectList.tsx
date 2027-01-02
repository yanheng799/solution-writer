import { useEffect, useState } from 'react'
import { Popconfirm, message } from 'antd'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { errorText } from '../api/error'
import { STAGE_LABEL, type Project } from '../types'
import { StageBadge } from '../components/StatusChip'

function notify(msg: string) {
  if (/^\[\d{3}/.test(msg)) message.error({ content: msg, duration: 4 })
  else message.success({ content: msg, duration: 2.2 })
}

const fmt = (iso: string) => iso.slice(0, 16).replace('T', ' ')

/** #/ 项目列表：创建 / 打开 / 重命名 / 删除（409 project_busy 提示） */
export function ProjectList() {
  const [projects, setProjects] = useState<Project[]>([])
  const [loading, setLoading] = useState(true)
  const [name, setName] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()

  const reload = async () => {
    setLoading(true)
    try {
      setProjects(await api.listProjects())
    } catch (e) {
      notify(errorText(e))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void reload()
  }, [])

  const create = async () => {
    if (!name.trim()) return
    setBusy(true)
    try {
      const p = await api.createProject(name.trim())
      setName('')
      notify('项目已创建，进入资料阶段')
      navigate(`/projects/${p.id}`)
    } catch (e) {
      notify(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="shell">
      <header className="masthead">
        <div className="masthead__left">
          <div className="tagline">
            <span>SOLUTION DOSSIER</span>
            <span>M3 · 前端设计基线</span>
          </div>
          <h1 className="wordmark">
            技术方案<em>写作台</em>
          </h1>
          <div className="tagline">
            <span>资料 → 参数 → 大纲 → 逐章写作 → 导出</span>
          </div>
        </div>
        <div className="masthead__meta">
          <div>单用户 · 本地部署</div>
          <div>React 18 / AntD 5 / Vite</div>
          <div>SSE 驱动 · 阶段凭据</div>
        </div>
      </header>

      <div className="newproj">
        <input
          className="input"
          placeholder="输入项目名称（例如：市政务云核心网络改造技术方案），回车创建"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void create()
          }}
        />
        <button className="btn btn--primary" disabled={busy || !name.trim()} onClick={() => void create()}>
          创建项目
        </button>
      </div>

      <ol className="projlist">
        {loading ? (
          <div className="empty">读取项目…</div>
        ) : projects.length === 0 ? (
          <div className="empty">暂无项目 · 输入名称创建第一个方案</div>
        ) : (
          projects.map((p, i) => (
            <li
              key={p.id}
              className="prow"
              style={{ animationDelay: `${60 + i * 55}ms` }}
              onClick={() => editing !== p.id && navigate(`/projects/${p.id}`)}
            >
              <div className="prow__no">P-{String(projects.length - i).padStart(2, '0')}</div>
              <div style={{ minWidth: 0 }}>
                {editing === p.id ? (
                  <input
                    className="input"
                    autoFocus
                    value={draft}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={async (e) => {
                      if (e.key === 'Enter') {
                        try {
                          await api.renameProject(p.id, draft)
                          setEditing(null)
                          notify('已重命名')
                          void reload()
                        } catch (err) {
                          notify(errorText(err))
                        }
                      }
                      if (e.key === 'Escape') setEditing(null)
                    }}
                  />
                ) : (
                  <div className="prow__name">{p.name}</div>
                )}
                <div className="prow__sub">
                  <span>{STAGE_LABEL[p.stage]}</span>
                  <span>更新 {fmt(p.updated_at)}</span>
                  <span>ID {p.id}</span>
                </div>
              </div>
              <div className="prow__stage">
                <StageBadge stage={p.stage} />
              </div>
              <div className="prow__acts" onClick={(e) => e.stopPropagation()}>
                <button className="btn btn--sm btn--quiet" onClick={() => navigate(`/projects/${p.id}`)}>
                  打开
                </button>
                <button
                  className="btn btn--sm btn--quiet"
                  onClick={() => {
                    setEditing(p.id)
                    setDraft(p.name)
                  }}
                >
                  重命名
                </button>
                <Popconfirm
                  title="删除该项目？"
                  description="项目目录与全部资料、章节一并删除，不可恢复"
                  okText="删除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={async () => {
                    try {
                      await api.deleteProject(p.id)
                      notify('项目已删除')
                      void reload()
                    } catch (e) {
                      notify(errorText(e))
                    }
                  }}
                >
                  <button className="btn btn--sm btn--quiet" style={{ color: 'var(--st-stale)' }}>
                    删除
                  </button>
                </Popconfirm>
              </div>
            </li>
          ))
        )}
      </ol>
    </div>
  )
}
