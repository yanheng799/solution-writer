/**
 * API 出口：默认走 mock（设计基线可直接验收），`VITE_USE_MOCK=false` 接真实后端。
 * 两者签名对齐 `mockApi`，因此调用侧只看一份类型。
 */
import { realApi } from './client'
import { mockApi } from './mock'

export const USE_MOCK = import.meta.env.VITE_USE_MOCK !== 'false'

export type Api = typeof mockApi

export const api: Api = USE_MOCK ? mockApi : (realApi as unknown as Api)
