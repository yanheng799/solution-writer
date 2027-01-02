/**
 * 真实后端客户端——与 `mockApi` 同签名（api/index.ts 按开关二选一）。
 * 契约即后端现状：错误体 `{"error":{"code","message"}}`、批量端点无分页。
 */
import type {
  Category,
  ChapterDetail,
  ChapterListItem,
  ExperienceItem,
  FileItem,
  ImageItem,
  Outline,
  ParamItem,
  ParamsPayload,
  Project,
  ProjectEvent,
  SkillCoverage,
  Stage,
} from '../types'
import { ApiError } from './error'

const BASE = '/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: init?.body instanceof FormData ? undefined : { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let code = 'http_error'
    let message = res.statusText
    try {
      const body = (await res.json()) as { error?: { code?: string; message?: string } }
      code = body.error?.code ?? code
      message = body.error?.message ?? message
    } catch {
      /* 非 JSON 错误体（如静态资源 404）保留 statusText */
    }
    throw new ApiError(res.status, code, message)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const realApi = {
  async listProjects(): Promise<Project[]> {
    const data = await request<{ items: Project[] }>('/projects')
    return data.items
  },

  createProject: (name: string) =>
    request<Project>('/projects', { method: 'POST', body: JSON.stringify({ name }) }),

  renameProject: (pid: string, name: string) =>
    request<Project>(`/projects/${pid}`, { method: 'PATCH', body: JSON.stringify({ name }) }),

  deleteProject: (pid: string) => request<void>(`/projects/${pid}`, { method: 'DELETE' }),

  getProject: (pid: string) => request<Project>(`/projects/${pid}`),

  async listFiles(pid: string): Promise<FileItem[]> {
    const data = await request<{ items: FileItem[] }>(`/projects/${pid}/files`)
    return data.items
  },

  uploadFile(pid: string, file: File, category: Category) {
    const form = new FormData()
    form.append('file', file)
    form.append('category', category)
    return request<FileItem>(`/projects/${pid}/files`, { method: 'POST', body: form })
  },

  reparseFile: (pid: string, fid: string) =>
    request<FileItem>(`/projects/${pid}/files/${fid}/reparse`, { method: 'POST' }),

  deleteFile: (pid: string, fid: string) =>
    request<void>(`/projects/${pid}/files/${fid}`, { method: 'DELETE' }),

  async fileMarkdown(pid: string, fid: string): Promise<string> {
    const res = await fetch(`${BASE}/projects/${pid}/files/${fid}/markdown`)
    if (!res.ok) throw new ApiError(res.status, 'parse_not_completed', 'markdown 不可用')
    return res.text()
  },

  extractParams: (pid: string) =>
    request<unknown>(`/projects/${pid}/params/extract`, { method: 'POST' }),

  listParams: (pid: string) => request<ParamsPayload>(`/projects/${pid}/params`),

  patchParam: (
    pid: string,
    itemId: string,
    patch: Partial<Pick<ParamItem, 'value' | 'unit' | 'note' | 'status' | 'canonical_name'>>,
  ) => request<ParamItem>(`/projects/${pid}/params/${itemId}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  }),

  createParam: (
    pid: string,
    body: { canonical_name: string; value: string; unit: string; note: string },
  ) => request<ParamItem>(`/projects/${pid}/params`, { method: 'POST', body: JSON.stringify(body) }),

  acceptAll: (pid: string) =>
    request<{ confirmed: number }>(`/projects/${pid}/params/accept-all`, { method: 'POST' }),

  confirmParams: (pid: string, ackEmpty: boolean) =>
    request<{ stage: Stage; confirmed: number }>(`/projects/${pid}/params/confirm`, {
      method: 'POST',
      body: JSON.stringify({ ack_empty: ackEmpty }),
    }),

  getOutline: (pid: string) => request<Outline>(`/projects/${pid}/outline`),
  getSkillCoverage: (pid: string) => request<SkillCoverage>(`/projects/${pid}/skills`),

  generateOutline: (pid: string) =>
    request<unknown>(`/projects/${pid}/outline/generate`, { method: 'POST' }),

  saveOutline: (pid: string, content_md: string) =>
    request<Outline>(`/projects/${pid}/outline`, { method: 'PUT', body: JSON.stringify({ content_md }) }),

  confirmOutline: (pid: string) =>
    request<{ version: number; created: number; kept: number; deleted: number }>(
      `/projects/${pid}/outline/confirm`,
      { method: 'POST' },
    ),

  async listChapters(pid: string): Promise<ChapterListItem[]> {
    const data = await request<{ items: ChapterListItem[] }>(`/projects/${pid}/chapters`)
    return data.items
  },

  getChapter: (pid: string, cid: string) =>
    request<ChapterDetail>(`/projects/${pid}/chapters/${cid}`),

  generateChapter: (
    pid: string,
    cid: string,
    opts: { rewrite_instruction?: string | null; target_chars?: number | null },
  ) => request<unknown>(`/projects/${pid}/chapters/${cid}/generate`, {
    method: 'POST',
    body: JSON.stringify({
      rewrite_instruction: opts.rewrite_instruction ?? null,
      target_chars: opts.target_chars ?? null,
    }),
  }),

  confirmChapter: (pid: string, cid: string, content_md: string | null) =>
    request<{ chapter: ChapterListItem; summary_regenerated: boolean }>(
      `/projects/${pid}/chapters/${cid}/confirm`,
      { method: 'POST', body: JSON.stringify({ content_md }) },
    ),

  recheckChapter: (pid: string, cid: string) =>
    request<{ chapter: ChapterListItem }>(`/projects/${pid}/chapters/${cid}/recheck`, { method: 'POST' }),

  recheckAll: (pid: string) =>
    request<{ rechecked: number }>(`/projects/${pid}/chapters/recheck-all`, {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),

  async listImages(pid: string): Promise<ImageItem[]> {
    const data = await request<{ items: ImageItem[] }>(`/projects/${pid}/images`)
    return data.items
  },

  replaceImage(pid: string, imgId: string, file: File) {
    const form = new FormData()
    form.append('file', file)
    return request<{ image: ImageItem }>(`/projects/${pid}/images/${imgId}/replace`, {
      method: 'POST',
      body: form,
    })
  },

  deleteImage: (pid: string, imgId: string) =>
    request<{ image: ImageItem; chapters_updated: string[] }>(`/projects/${pid}/images/${imgId}`, {
      method: 'DELETE',
    }),

  async getDocument(pid: string): Promise<string> {
    const res = await fetch(`${BASE}/projects/${pid}/document`)
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null
      throw new ApiError(res.status, body?.error?.code ?? 'http_error', body?.error?.message ?? '全文不可用')
    }
    return res.text()
  },

  async getDocx(pid: string): Promise<Blob> {
    // 取 fetch+blob（§7.3）：错误体为 JSON 时仍能解析 409 message
    const res = await fetch(`${BASE}/projects/${pid}/export/docx`)
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null
      throw new ApiError(res.status, body?.error?.code ?? 'http_error', body?.error?.message ?? '导出失败')
    }
    return res.blob()
  },

  async listExperiences(pid: string): Promise<ExperienceItem[]> {
    const data = await request<{ items: ExperienceItem[] }>(`/projects/${pid}/experiences`)
    return data.items
  },

  async listGlobalExperiences(): Promise<ExperienceItem[]> {
    const data = await request<{ items: ExperienceItem[] }>('/experiences?scope=global')
    return data.items
  },

  subscribe(pid: string, cb: (e: ProjectEvent) => void): () => void {
    const es = new EventSource(`${BASE}/projects/${pid}/events`)
    // 与后端 event_names.EMITTED_EVENTS 对齐（D47），tests/test_sse_contract.py 把关
    const names = [
      'connected',
      'project.stage',
      'file.parse.status',
      'file.parse.progress',
      'file.parse.completed',
      'file.parse.failed',
      'params.extract.started',
      'params.extract.completed',
      'params.extract.failed',
      'params.updated',
      'outline.started',
      'outline.completed',
      'outline.failed',
      'outline.confirmed',
      'chapter.started',
      'chapter.delta',
      'chapter.review',
      'chapter.awaiting_confirm',
      'chapter.failed',
      'chapter.confirmed',
      'chapter.rechecked',
      'chapter.stale',
      'experience.distilled',
    ]
    const handler = (ev: MessageEvent) => {
      let data: Record<string, unknown> = {}
      try {
        data = JSON.parse(ev.data) as Record<string, unknown>
      } catch {
        /* heartbeat 空 data 等 */
      }
      cb({ event: (ev as MessageEvent & { type: string }).type, data })
    }
    names.forEach((n) => es.addEventListener(n, handler as EventListener))
    // 本地断线标记（非线协议事件）：浏览器自动重连成功后由 connected 复位
    es.onerror = () => cb({ event: 'sse.error', data: {} })
    return () => es.close()
  },

  resolveImageSrc(src: string): string {
    return src
  },

  isMock: false,
}

export type RealApi = typeof realApi
