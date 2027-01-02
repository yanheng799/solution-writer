import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

interface Props {
  content: string
  /** mock 模式下把 /images/<id>/content 映射到可离线渲染的 data URI */
  resolveImage?: (src: string) => string
  onImageClick?: (imgId: string) => void
  className?: string
}

const IMG_ID = /\/images\/([^/]+)\/content/

/** 渲染态：react-markdown + remark-gfm（§7.1）；图片点击 → 替换弹窗 */
export function MarkdownView({ content, resolveImage, onImageClick, className }: Props) {
  return (
    <div className={`md ${className ?? ''}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          img: ({ src, alt }) => {
            const raw = typeof src === 'string' ? src : ''
            const id = IMG_ID.exec(raw)?.[1]
            const shown = resolveImage ? resolveImage(raw) : raw
            return (
              <span className="imgsrc">
                <img
                  src={shown}
                  alt={alt ?? ''}
                  loading="lazy"
                  onClick={() => id && onImageClick?.(id)}
                  style={{ cursor: id && onImageClick ? 'zoom-in' : 'default' }}
                />
              </span>
            )
          },
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
          table: ({ children }) => (
            <div style={{ overflowX: 'auto' }}>
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}
