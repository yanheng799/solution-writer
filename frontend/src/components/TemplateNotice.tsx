import type { FileItem } from '../types'
import { templateState } from '../utils/template'

/**
 * 模板状态提示：让用户知道模板"影响什么、现在是否生效"。
 * 模板不进 docx 版式（§1 非目标），只影响大纲结构与章节目标字数。
 */
export function TemplateNotice({ files }: { files: FileItem[] }) {
  const tpl = templateState(files)
  const cls = tpl.status === 'failed' ? 'notice notice--warn' : 'notice'

  if (tpl.status === 'ready') {
    return (
      <div className={cls}>
        <b>模板已生效</b>：{tpl.name} · 大纲参考其章节结构，章节目标字数取模板正文中位数。
      </div>
    )
  }
  if (tpl.status === 'parsing') {
    return (
      <div className={cls}>
        <b>模板解析中</b>：完成前大纲不参考其结构，目标字数暂用默认 2000。
      </div>
    )
  }
  if (tpl.status === 'failed') {
    return (
      <div className={cls}>
        <b>模板解析失败</b>：{tpl.name} 不参与大纲结构与字数推导，可重新解析后再确认大纲。
      </div>
    )
  }
  return (
    <div className={cls}>
      <b>尚无模板</b>（可选）：大纲按通用结构生成，章节目标字数回落到 2000。补充一份
      .docx 模板可让结构与篇幅更贴合既有文体。
    </div>
  )
}
