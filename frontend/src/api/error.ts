/**
 * 前端错误对象——与后端 `{"error":{"code","message"}}` 对齐（api/errors.py）。
 * UI 依据 `code` 做差异化文案：busy 类 409 用 message 展示、门禁用 message 列清单。
 */
export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

/** 统一把任意异常收敛成可直接展示的一行文案 */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) return `[${e.status} ${e.code}] ${e.message}`
  if (e instanceof Error) return e.message
  return String(e)
}
