import { useEffect, useState } from 'react'
import { message } from 'antd'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
import { ChapterCard } from '../components/ChapterCard'
import { ExperienceDrawer } from '../components/ExperienceDrawer'
import { FullDocView } from '../components/FullDocView'
import { ImageReplaceModal } from '../components/ImageReplaceModal'
import { MaterialsView } from '../components/MaterialsView'
import { OutlineView } from '../components/OutlineView'
import { ParamTable } from '../components/ParamTable'
import { StageBadge } from '../components/StatusChip'
import { useWorkspace } from '../hooks/useWorkspace'
import { ChaptersNav } from '../panels/ChaptersNav'
import { ExportBar } from '../panels/ExportBar'
import { FilesPanel } from '../panels/FilesPanel'
import { OutlinePanel } from '../panels/OutlinePanel'
import { ParamsPanel } from '../panels/ParamsPanel'
import { STAGE_LABEL, STAGE_NOTE, STAGE_ORDER, type Stage } from '../types'

type View = 'files' | 'params' | 'outline' | 'chapters' | 'doc'

const VIEWS: { key: View; label: string }[] = [
  { key: 'files', label: '资料' },
  { key: 'params', label: '参数' },
  { key: 'outline', label: '大纲' },
  { key: 'chapters', label: '章节' },
  { key: 'doc', label: '全文' },
]

const DEFAULT_VIEW: Record<Stage, View> = {
  materials: 'files',
  params_pending: 'params',
  outline_pending: 'outline',
  writing: 'chapters',
  completed: 'chapters',
}

/** #/projects/:pid 工作台：左栏阶段驱动 + 右栏文档流（§7.2） */
export function Workspace() {
  const { pid = '' } = useParams()
  const navigate = useNavigate()
  const data = useWorkspace(pid)
  const [view, setView] = useState<View>('chapters')
  const [collapsed, setCollapsed] = useState(false)
  const [imgId, setImgId] = useState<string | null>(null)
  const [expOpen, setExpOpen] = useState(false)
  const [activeChapter, setActiveChapter] = useState<string | null>(null)
  const [focusFile, setFocusFile] = useState<string | null>(null)

  const stage: Stage = data.project?.stage ?? 'materials'

  const notify = (msg: string) => {
    if (/^\[\d{3}/.test(msg)) message.error({ content: msg, duration: 4 })
    else message.success({ content: msg, duration: 2.2 })
  }

  // 阶段切换 → 右栏默认视图（用户手动切换后不覆盖，仅阶段变化时重置）
  useEffect(() => {
    setView(DEFAULT_VIEW[stage])
  }, [stage])

  // 章节导航点击 → 定位到卡片
  useEffect(() => {
    if (!activeChapter || view !== 'chapters') return
    const t = window.setTimeout(() => {
      document
        .getElementById(`chapter-${activeChapter}`)
        ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 80)
    return () => window.clearTimeout(t)
  }, [activeChapter, view])

  const stageIndex = STAGE_ORDER.indexOf(stage)

  const railPanel = (() => {
    switch (stage) {
      case 'materials':
        return (
          <FilesPanel
            pid={pid}
            stage={stage}
            files={data.files}
            refresh={data.refreshFiles}
            notify={notify}
          />
        )
      case 'params_pending':
        return <ParamsPanel pid={pid} params={data.params} refresh={data.refreshParams} notify={notify} />
      case 'outline_pending':
        return (
          <OutlinePanel
            pid={pid}
            outline={data.outline}
            files={data.files}
            skills={data.skills}
            refresh={data.refreshOutline}
            notify={notify}
          />
        )
      default:
        return (
          <ChaptersNav
            pid={pid}
            chapters={data.chapters}
            activeId={activeChapter}
            onSelect={(id) => {
              setActiveChapter(id)
              setView('chapters')
            }}
            running={data.running}
            refresh={data.refreshChapters}
            notify={notify}
          />
        )
    }
  })()

  const body = (() => {
    if (view === 'files') {
      return (
        <MaterialsView
          pid={pid}
          files={data.files}
          focusFileId={focusFile}
          onFocusHandled={() => setFocusFile(null)}
        />
      )
    }
    if (view === 'params') {
      return data.params ? (
        <ParamTable
          pid={pid}
          data={data.params}
          editable={stage !== 'materials'}
          refresh={data.refreshParams}
          notify={notify}
          onCite={(fileId) => {
            setFocusFile(fileId)
            setView('files')
          }}
        />
      ) : (
        <div className="blank">尚未抽取参数 · 请先在资料阶段执行参数抽取</div>
      )
    }
    if (view === 'outline') {
      return (
        <OutlineView
          pid={pid}
          outline={data.outline}
          stage={stage}
          refresh={data.refreshOutline}
          notify={notify}
        />
      )
    }
    if (view === 'doc') {
      return (
        <FullDocView
          pid={pid}
          projectName={data.project?.name ?? ''}
          chapterCount={data.chapters.length}
          resolveImage={api.resolveImageSrc}
          onImage={(id) => setImgId(id)}
        />
      )
    }
    return (
      <div className="chapters">
        {data.chapters.length === 0 ? (
          <div className="blank">尚无章节 · 确认大纲后自动落地</div>
        ) : (
          [...data.chapters]
            .sort((a, b) => a.order_index - b.order_index)
            .map((c, i) => {
              const detail = data.details[c.id]
              if (!detail) return null
              return (
                <div id={`chapter-${c.id}`} key={c.id}>
                  <ChapterCard
                    pid={pid}
                    detail={{ ...detail, status: c.status }}
                    streamText={c.status === 'writing' ? (data.deltas[c.id] ?? '') : undefined}
                    delay={i * 45}
                    skill={data.skills?.items.find((it) => it.title === c.title) ?? null}
                    refresh={data.refreshChapters}
                    notify={notify}
                    onImage={(id) => setImgId(id)}
                    resolveImage={api.resolveImageSrc}
                  />
                </div>
              )
            })
        )}
      </div>
    )
  })()

  if (!data.project && data.loading) return <div className="blank">载入项目…</div>

  return (
    <div className={`ws ${collapsed ? 'ws--collapsed' : ''}`}>
      <aside className="rail">
        {collapsed ? (
          <div className="rail-edge">
            <button onClick={() => setCollapsed(false)}>展开 ▸</button>
            <span>{STAGE_LABEL[stage]}</span>
            <span>{data.project?.name}</span>
          </div>
        ) : (
          <>
            <div className="rail__head">
              <button className="rail__back" onClick={() => navigate('/')}>
                ← 项目列表
              </button>
              <StageBadge stage={stage} />
              <h2 className="rail__proj">{data.project?.name ?? '…'}</h2>
              <div className="rail__sse">
                <span className={data.connected ? 'live' : 'dead'}>
                  ● {data.connected ? 'SSE 已连接' : 'SSE 重连中'}
                </span>
                <span style={{ marginLeft: 'auto' }}>
                  <button
                    onClick={() => setCollapsed(true)}
                    style={{
                      background: 'none',
                      border: 0,
                      cursor: 'pointer',
                      fontFamily: 'var(--font-mono)',
                      fontSize: 9.5,
                      letterSpacing: '0.12em',
                      color: 'var(--ink-3)',
                    }}
                  >
                    ◂ 折叠
                  </button>
                </span>
              </div>
            </div>

            <div className="rail__scroll">
              <div className="steps">
                {STAGE_ORDER.map((s, i) => (
                  <div
                    key={s}
                    className={`step ${i === stageIndex ? 'step--active' : i < stageIndex ? 'step--done' : ''}`}
                  >
                    <span className="step__no">{String(i + 1).padStart(2, '0')}</span>
                    <span className="step__label">{STAGE_LABEL[s]}</span>
                    <span className="step__right">
                      {i < stageIndex ? '✓' : i === stageIndex ? '进行中' : ''}
                    </span>
                  </div>
                ))}
              </div>

              {railPanel}
            </div>

            <div className="railfoot">
              <ExportBar
                pid={pid}
                projectName={data.project?.name ?? ''}
                stage={stage}
                chapters={data.chapters}
                notify={notify}
              />
              <button className="btn btn--sm btn--quiet btn--block" onClick={() => setExpOpen(true)}>
                写作经验（只读）
              </button>
            </div>
          </>
        )}
      </aside>

      <main className="doc">
        <div className="doc__bar">
          <div className="switch">
            {VIEWS.map((v) => (
              <button
                key={v.key}
                className={`switch__tab ${view === v.key ? 'switch__tab--on' : ''}`}
                onClick={() => setView(v.key)}
              >
                {v.label}
              </button>
            ))}
          </div>
          <div className="doc__hint">
            {STAGE_NOTE[stage]}
            {data.staleCount > 0 ? ` · ${data.staleCount} 章待复核` : ''}
            {data.awaitingCount > 0 ? ` · ${data.awaitingCount} 章待确认` : ''}
          </div>
        </div>

        <div className="doc__scroll">
          <div className="doc__inner">
            {data.error ? <div className="notice notice--danger">{data.error}</div> : null}
            {body}
          </div>
        </div>
      </main>

      <ImageReplaceModal
        pid={pid}
        imgId={imgId}
        images={data.images}
        onClose={() => setImgId(null)}
        refresh={() => {
          void data.refreshImages()
          void data.refreshChapters()
        }}
        notify={notify}
      />
      <ExperienceDrawer
        pid={pid}
        open={expOpen}
        version={data.expVersion}
        onClose={() => setExpOpen(false)}
      />
    </div>
  )
}
