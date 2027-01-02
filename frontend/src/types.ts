/**
 * 前后端契约类型（对齐后端响应体，见 api/params.py、api/chapters.py、
 * api/outline.py、api/files.py、services/writing.py）。
 */

export type Stage =
  | 'materials'
  | 'params_pending'
  | 'outline_pending'
  | 'writing'
  | 'completed'

export const STAGE_ORDER: Stage[] = [
  'materials',
  'params_pending',
  'outline_pending',
  'writing',
  'completed',
]

export const STAGE_LABEL: Record<Stage, string> = {
  materials: '资料准备',
  params_pending: '参数确认',
  outline_pending: '大纲确认',
  writing: '逐章写作',
  completed: '导出交付',
}

export const STAGE_NOTE: Record<Stage, string> = {
  materials: '上传项目资料 / 模板 / 优秀样例',
  params_pending: '裁决抽取出的关键参数',
  outline_pending: '生成并确认章节大纲',
  writing: '流式生成逐章正文并确认',
  completed: '全部章节已确认，可导出 docx',
}

export type Category = 'project_material' | 'template' | 'exemplar'

export const CATEGORY_LABEL: Record<Category, string> = {
  project_material: '项目资料',
  template: '模板',
  exemplar: '优秀样例',
}

export type ParseStatus =
  | 'pending'
  | 'uploaded'
  | 'submitted'
  | 'parsing'
  | 'completed'
  | 'failed'

export type ParamStatus = 'candidate' | 'confirmed' | 'modified' | 'rejected'

export type ChapterStatus =
  | 'pending'
  | 'writing'
  | 'awaiting_confirm'
  | 'confirmed'
  | 'stale'
  | 'failed'

export interface Project {
  id: string
  name: string
  stage: Stage
  created_at: string
  updated_at: string
  files?: { total: number; by_parse_status: Record<string, number> }
}

export interface FileItem {
  id: string
  category: Category
  original_filename: string
  parse_status: ParseStatus
  file_size: number
  chunk_count: number
  image_count: number
  parse_error_code?: string | null
  parse_error_message?: string | null
  created_at: string
  updated_at: string
}

export interface Citation {
  file_id?: string
  file_name?: string
  chunk_id?: number
  page_no?: number
  quote?: string
}

export interface ParamItem {
  id: string
  project_id: string
  canonical_name: string
  value: string
  unit: string
  note: string
  status: ParamStatus
  original_value: string | null
  citations: Citation[]
  conflict_group: string | null
  updated_at: string
}

export interface ParamsPayload {
  stage: Stage
  counts: Record<ParamStatus, number>
  conflict_group_count: number
  truncated: number
  items: ParamItem[]
}

export interface Outline {
  content_md: string
  status: 'draft' | 'confirmed'
  version: number
  updated_at: string
}

export interface ReviewIssue {
  severity: 'high' | 'medium' | 'low'
  type: 'param' | 'structure' | 'consistency' | 'citation' | 'style'
  quote: string
  suggestion: string
}

export interface StaleReason {
  param_id: string
  name: string
  old_value: string
  new_value: string
}

export interface ChapterListItem {
  id: string
  order_index: number
  title: string
  level: number
  status: ChapterStatus
  truncated: boolean
  summary: string
  summary_stale: boolean
  stale_reasons: StaleReason[]
  review_issue_count: number
  word_count: number
  target_chars: number | null
  updated_at: string
}

export interface ChapterDetail extends ChapterListItem {
  outline_note: string
  content_md: string
  error_code: string | null
  error_message: string | null
  reviews: {
    round: number
    issues: ReviewIssue[]
    applied: boolean
    created_at: string
  }[]
}

export interface ImageItem {
  id: string
  source_file_id: string | null
  zip_entry_name: string
  width: number | null
  height: number | null
  page_no: number | null
  source: 'parsed' | 'user_upload'
  status: 'active' | 'deleted'
  created_at: string
  /** 仅 mock 使用：离线可渲染的 data URI；真实后端走 content 端点 */
  content_url?: string
}

export interface ExperienceItem {
  id: string
  scope: 'project' | 'global'
  category: 'preference' | 'structure' | 'review'
  content: string
  source: 'edit' | 'rewrite' | 'review' | 'template' | 'exemplar'
  source_chapter_id: string | null
  adopt_count: number
  updated_at: string
}

export interface RunningInfo {
  run_id: string
  kind: string
  chapter_id: string | null
}

export interface ConnectedSnapshot {
  snapshot: { file_id: string; parse_status: ParseStatus }[]
  project: {
    stage: Stage | null
    running: RunningInfo | null
    counts: Record<string, number>
  }
}

/** SSE 事件（§7.5 分发表）；payload 按事件类型各有形状，消费端按需收窄 */
export interface ProjectEvent {
  event: string
  data: Record<string, unknown>
}

/** 章节 skill 覆盖度（GET /projects/{pid}/skills）：章级路径 + 其下节级命中 */
export interface SkillSectionCoverage {
  title: string
  matched: string | null
  layers: number
  missing: boolean
}

export interface SkillChapterCoverage {
  title: string
  matched: string | null
  layers: number
  missing: boolean
  sections: SkillSectionCoverage[]
}

export interface SkillCoverage {
  enabled: boolean
  template: string
  procedure: string
  items: SkillChapterCoverage[]
}
