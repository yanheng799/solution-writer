import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type {
  ChapterDetail,
  ChapterListItem,
  FileItem,
  ImageItem,
  Outline,
  ParamsPayload,
  Project,
  RunningInfo,
  SkillCoverage,
} from '../types'
import { useProjectEvents } from './useProjectEvents'

export interface WorkspaceData {
  project: Project | null
  files: FileItem[]
  params: ParamsPayload | null
  outline: Outline | null
  skills: SkillCoverage | null
  chapters: ChapterListItem[]
  details: Record<string, ChapterDetail>
  images: ImageItem[]
  /** chapter.delta 累积缓冲：按 chapter_id 分桶，收尾事件到达即弃用 */
  deltas: Record<string, string>
  connected: boolean
  loading: boolean
  error: string | null
  running: RunningInfo | null
  expVersion: number
  staleCount: number
  awaitingCount: number
  confirmedCount: number
  allConfirmed: boolean
  refreshProject: () => Promise<void>
  refreshFiles: () => Promise<void>
  refreshParams: () => Promise<void>
  refreshOutline: () => Promise<void>
  refreshChapters: () => Promise<void>
  refreshImages: () => Promise<void>
  refreshAll: () => Promise<void>
  putDetail: (d: ChapterDetail) => void
  clearDelta: (cid: string) => void
}

/**
 * 工作台数据聚合：面板级 hooks 的合并入口（不引 Redux / React Query，§7.1）。
 * 所有重取都可就地调用，SSE 事件表（§7.5）在此统一分发。
 */
export function useWorkspace(pid: string | undefined): WorkspaceData {
  const [project, setProject] = useState<Project | null>(null)
  const [files, setFiles] = useState<FileItem[]>([])
  const [params, setParams] = useState<ParamsPayload | null>(null)
  const [outline, setOutline] = useState<Outline | null>(null)
  const [skills, setSkills] = useState<SkillCoverage | null>(null)
  const [chapters, setChapters] = useState<ChapterListItem[]>([])
  const [details, setDetails] = useState<Record<string, ChapterDetail>>({})
  const [images, setImages] = useState<ImageItem[]>([])
  const [deltas, setDeltas] = useState<Record<string, string>>({})
  const [running, setRunning] = useState<RunningInfo | null>(null)
  const [expVersion, setExpVersion] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const alive = useRef(true)

  const refreshProject = useCallback(async () => {
    if (!pid) return
    try {
      const p = await api.getProject(pid)
      if (alive.current) setProject(p)
    } catch (e) {
      if (alive.current) setError((e as Error).message)
    }
  }, [pid])

  const refreshFiles = useCallback(async () => {
    if (!pid) return
    try {
      const items = await api.listFiles(pid)
      if (alive.current) setFiles(items)
    } catch {
      /* 阶段未就绪时静默（列表端点恒可用，此处仅防御） */
    }
  }, [pid])

  const refreshParams = useCallback(async () => {
    if (!pid) return
    try {
      const data = await api.listParams(pid)
      if (alive.current) setParams(data)
    } catch {
      if (alive.current) setParams(null)
    }
  }, [pid])

  const refreshOutline = useCallback(async () => {
    if (!pid) return
    try {
      const data = await api.getOutline(pid)
      if (alive.current) setOutline(data)
    } catch {
      if (alive.current) setOutline(null)
    }
  }, [pid])

  const refreshSkills = useCallback(async () => {
    if (!pid) return
    try {
      const data = await api.getSkillCoverage(pid)
      if (alive.current) setSkills(data)
    } catch {
      if (alive.current) setSkills(null)
    }
  }, [pid])

  const refreshChapters = useCallback(async () => {
    if (!pid) return
    try {
      const items = await api.listChapters(pid)
      if (!alive.current) return
      setChapters(items)
      const full = await Promise.all(items.map((c) => api.getChapter(pid, c.id)))
      if (!alive.current) return
      const map: Record<string, ChapterDetail> = {}
      full.forEach((c) => (map[c.id] = c))
      setDetails(map)
    } catch (e) {
      if (alive.current) setError((e as Error).message)
    }
  }, [pid])

  const refreshImages = useCallback(async () => {
    if (!pid) return
    try {
      const items = await api.listImages(pid)
      if (alive.current) setImages(items)
    } catch {
      if (alive.current) setImages([])
    }
  }, [pid])

  const refreshAll = useCallback(async () => {
    await Promise.all([refreshProject(), refreshFiles(), refreshParams(), refreshOutline(), refreshSkills(), refreshChapters(), refreshImages()])
  }, [refreshProject, refreshFiles, refreshParams, refreshOutline, refreshSkills, refreshChapters, refreshImages])

  const putDetail = useCallback((d: ChapterDetail) => {
    setDetails((prev) => ({ ...prev, [d.id]: d }))
  }, [])

  const clearDelta = useCallback((cid: string) => {
    setDeltas((prev) => {
      if (!(cid in prev)) return prev
      const next = { ...prev }
      delete next[cid]
      return next
    })
  }, [])

  // 首次进入：拉全量快照
  useEffect(() => {
    alive.current = true
    setLoading(true)
    setError(null)
    void refreshAll().finally(() => {
      if (alive.current) setLoading(false)
    })
    return () => {
      alive.current = false
    }
  }, [refreshAll])

  /* ------------------------------------------------ §7.5 事件分发表 */

  const connected = useProjectEvents(pid, (e) => {
    const d = e.data as Record<string, unknown>
    switch (e.event) {
      case 'connected': {
        const p = d.project as { stage?: string; running?: RunningInfo | null } | undefined
        setRunning(p?.running ?? null)
        void refreshProject()
        void refreshFiles()
        void refreshParams()
        void refreshOutline()
        void refreshChapters()
        void refreshImages()
        break
      }
      case 'project.stage':
        void refreshProject()
        void refreshOutline()
        void refreshChapters()
        void refreshParams()
        break
      case 'file.created':
      case 'file.parse.progress':
      case 'file.parse.completed':
      case 'file.parse.failed':
      case 'file.deleted':
        void refreshFiles()
        break
      case 'params.extract.started':
        setRunning({ run_id: 'extract', kind: 'params_extract', chapter_id: null })
        break
      case 'params.extract.completed':
        setRunning(null)
        void refreshParams()
        void refreshProject()
        break
      case 'params.updated':
        void refreshParams()
        void refreshChapters()
        break
      case 'params.confirmed':
        void refreshProject()
        void refreshParams()
        break
      case 'outline.started':
        setRunning({ run_id: 'outline', kind: 'outline', chapter_id: null })
        break
      case 'outline.updated':
        setRunning(null)
        void refreshOutline()
        break
      case 'outline.confirmed':
        void refreshOutline()
        void refreshChapters()
        void refreshProject()
        break
      case 'chapter.started': {
        const cid = String(d.chapter_id ?? '')
        setRunning({ run_id: 'chapter', kind: 'chapter', chapter_id: cid })
        setDeltas((prev) => ({ ...prev, [cid]: '' }))
        setChapters((prev) =>
          prev.map((c) => (c.id === cid ? { ...c, status: 'writing' } : c)),
        )
        break
      }
      case 'chapter.delta': {
        const cid = String(d.chapter_id ?? '')
        const delta = String(d.delta ?? '')
        setDeltas((prev) => ({ ...prev, [cid]: (prev[cid] ?? '') + delta }))
        break
      }
      case 'chapter.review':
        break
      case 'chapter.awaiting_confirm':
      case 'chapter.failed': {
        const cid = String(d.chapter_id ?? '')
        setRunning(null)
        clearDelta(cid)
        void refreshChapters()
        void refreshProject()
        break
      }
      case 'chapter.confirmed':
      case 'chapter.rechecked':
        setRunning(null)
        void refreshChapters()
        void refreshProject()
        break
      case 'chapter.stale':
        void refreshChapters()
        break
      case 'image.updated':
        void refreshImages()
        void refreshChapters()
        break
      case 'experience.distilled':
        setExpVersion((v) => v + 1)
        break
      default:
        break // heartbeat 忽略
    }
  })

  const staleCount = chapters.filter((c) => c.status === 'stale').length
  const awaitingCount = chapters.filter((c) => c.status === 'awaiting_confirm').length
  const confirmedCount = chapters.filter((c) => c.status === 'confirmed').length
  const allConfirmed = chapters.length > 0 && confirmedCount === chapters.length

  return useMemo(
    () => ({
      project,
      files,
      params,
      outline,
      skills,
      chapters,
      details,
      images,
      deltas,
      connected,
      loading,
      error,
      running,
      expVersion,
      staleCount,
      awaitingCount,
      confirmedCount,
      allConfirmed,
      refreshProject,
      refreshFiles,
      refreshParams,
      refreshOutline,
      refreshSkills,
      refreshChapters,
      refreshImages,
      refreshAll,
      putDetail,
      clearDelta,
    }),
    [
      project, files, params, outline, skills, chapters, details, images, deltas, connected,
      loading, error, running, expVersion, staleCount, awaitingCount, confirmedCount,
      allConfirmed, refreshProject, refreshFiles, refreshParams, refreshOutline,
      refreshSkills, refreshChapters, refreshImages, refreshAll, putDetail, clearDelta,
    ],
  )
}
