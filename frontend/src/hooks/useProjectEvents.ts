import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { ProjectEvent } from '../types'

/**
 * 项目级 SSE 订阅（docs/m3-design.md §7.5）：浏览器原生 EventSource 自动重连，
 * 每次 `connected` 到达由调用方重取快照兜底（后端 at-most-once 无回放）。
 */
export function useProjectEvents(
  pid: string | undefined,
  onEvent: (e: ProjectEvent) => void,
): boolean {
  const [connected, setConnected] = useState(false)
  const handler = useRef(onEvent)
  handler.current = onEvent

  useEffect(() => {
    if (!pid) return
    setConnected(false)
    const off = api.subscribe(pid, (e) => {
      if (e.event === 'connected') setConnected(true)
      else if (e.event === 'sse.error') setConnected(false) // 断线即复位，重连由 connected 帧恢复
      handler.current(e)
    })
    return off
  }, [pid])

  return connected
}
