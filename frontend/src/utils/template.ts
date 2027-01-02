import type { FileItem } from '../types'

export type TemplateStatus = 'ready' | 'parsing' | 'failed' | 'none'

export interface TemplateState {
  status: TemplateStatus
  name: string | null
}

const BUSY = ['pending', 'uploaded', 'submitted', 'parsing']

/**
 * 模板状态推导：模板参与两条后端链路——大纲结构参考（services/outline.py）
 * 与目标字数中位数（services/context.py::resolve_target_chars），都要求已解析。
 */
export function templateState(files: FileItem[]): TemplateState {
  const templates = files.filter((f) => f.category === 'template')
  const ready = templates.find((f) => f.parse_status === 'completed')
  if (ready) return { status: 'ready', name: ready.original_filename }
  if (templates.some((f) => BUSY.includes(f.parse_status))) {
    return { status: 'parsing', name: null }
  }
  const failed = templates.find((f) => f.parse_status === 'failed')
  if (failed) return { status: 'failed', name: failed.original_filename }
  return { status: 'none', name: null }
}
