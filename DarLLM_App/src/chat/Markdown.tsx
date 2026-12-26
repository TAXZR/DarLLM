import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import { core } from '../core'
import { textDirection } from './direction'
import { MindMap } from './MindMap'

interface Node {
  type: string
  tagName?: string
  value?: string
  properties?: Record<string, unknown>
  children?: Node[]
}

const isMath = (node: Node) => [node.properties?.className].flat().includes('katex')

/** Wraps each word so that only the words that just arrived fade in. */
export function wrapWords() {
  const visit = (node: Node) => {
    if (!node.children || node.tagName === 'pre' || node.tagName === 'code' || isMath(node)) return
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type !== 'text') {
        visit(child)
        return [child]
      }
      return child.value!.split(/(\s+)/).filter(Boolean).map((part) =>
        /\S/.test(part)
          ? { type: 'element', tagName: 'span', properties: { className: ['w'] }, children: [{ type: 'text', value: part }] }
          : { type: 'text', value: part },
      )
    })
  }
  return (tree: Node) => visit(tree)
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const pre = useRef<HTMLPreElement>(null)
  const [copied, setCopied] = useState(false)
  const className = (children as { props?: { className?: string } } | undefined)?.props?.className ?? ''
  const language = /language-([\w+#-]+)/.exec(className)?.[1] ?? ''
  const copy = async () => {
    try {
      await navigator.clipboard.writeText((pre.current?.textContent ?? '').replace(/\n$/, ''))
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  return (
    <div className="code">
      <header>
        <span>{language}</span>
        <button type="button" onClick={copy}>
          {copied ? 'انتسخ' : 'نسخ'}
        </button>
      </header>
      <pre ref={pre}>{children}</pre>
    </div>
  )
}

/** Up to here a table that does not fit turns its rows into cards. A wider window lets it slide. */
const NARROW = 600

function Table({ dir, children }: { dir?: 'rtl' | 'ltr' | 'auto'; children?: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const fit = useCallback(() => {
    const el = box.current!
    const names = [...el.querySelectorAll('th')].map((th) => th.textContent ?? '')
    for (const row of el.querySelectorAll('tbody tr')) [...row.children].forEach((cell, i) => cell.setAttribute('data-name', names[i] ?? ''))
    // Only as a table does it show how wide it wants to be.
    el.classList.remove('cards')
    el.classList.toggle('cards', el.clientWidth < NARROW && el.scrollWidth > el.clientWidth)
  }, [])
  // After each change, because the rows of a live answer come one by one.
  useLayoutEffect(fit)
  useEffect(() => {
    let width = box.current!.clientWidth
    const watch = new ResizeObserver(() => {
      if (box.current!.clientWidth === width) return
      width = box.current!.clientWidth
      fit()
    })
    watch.observe(box.current!)
    return () => watch.disconnect()
  }, [fit])
  return (
    <div className="table" ref={box}>
      <table dir={dir}>{children}</table>
    </div>
  )
}

const plainText = (node?: Node): string => node?.value ?? node?.children?.map(plainText).join('') ?? ''
const direction = (node: unknown) => textDirection(plainText(node as Node))

const components: Components = {
  p: ({ node, children }) => <p dir={direction(node)}>{children}</p>,
  // The list decides for its items, so one English item does not jump to the other side.
  ul: ({ node, children }) => <ul dir={direction(node)}>{children}</ul>,
  ol: ({ node, children, start }) => <ol dir={direction(node)} start={start}>{children}</ol>,
  h1: ({ children }) => <h3>{children}</h3>,
  h2: ({ children }) => <h3>{children}</h3>,
  h3: ({ children }) => <h4>{children}</h4>,
  h4: ({ children }) => <h4>{children}</h4>,
  blockquote: ({ node, children }) => <blockquote dir={direction(node)}>{children}</blockquote>,
  table: ({ node, children }) => <Table dir={direction(node)}>{children}</Table>,
  pre: ({ node, children }) => {
    const code = (node as Node | undefined)?.children?.[0]
    const isMap = [code?.properties?.className].flat().includes('language-mindmap')
    return isMap ? <MindMap source={plainText(code)} /> : <CodeBlock>{children}</CodeBlock>
  },
  // A remote image would call out to the internet as soon as it is shown.
  img: ({ alt }) => <span className="muted">[{alt || 'صورة'}]</span>,
  a: ({ href, children }) => (
    <a
      href={href}
      title={href}
      onClick={(event) => {
        event.preventDefault()
        if (href && /^https?:\/\//i.test(href)) core.openLink(href)
      }}
    >
      {children}
    </a>
  ),
}

export const Markdown = memo(function Markdown({ text, live }: { text: string; live: boolean }) {
  const plugins = useMemo(() => (live ? [rehypeKatex, rehypeHighlight, wrapWords] : [rehypeKatex, rehypeHighlight]), [live])
  return (
    <div className="md" dir={textDirection(text.replace(/```[\s\S]*?(```|$)/g, ''))}>
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={plugins as never} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
})
