import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { core, type Attachment, type EditStep, type Preview } from '../core'
import { fileKind, type FileKind } from '../files'

type Values = Record<string, string>

type Field = { name: string; label: string; optional?: boolean } & (
  | { type: 'text'; hint: string; ltr?: boolean; reads: RegExp; wrong: string }
  | { type: 'number'; min: number; max: number; hint?: string }
  | { type: 'choice'; options: [value: string, label: string][] }
)

interface Tool {
  id: string
  label: string
  /** The files it takes. */
  kinds: FileKind[]
  fields: Field[]
  /** What runs, or null while something is missing. */
  step: (values: Values, files: Attachment[]) => EditStep | null
  /** What the conversation shows as the user's message. */
  say: (values: Values, files: Attachment[]) => string
}

const turn: Field = {
  name: 'turn',
  label: 'الاتجاه',
  type: 'choice',
  options: [
    ['90', 'يمين'],
    ['270', 'يسار'],
    ['180', 'مقلوبة'],
  ],
}
const turned: Record<string, string> = { 90: 'يمين', 270: 'يسار', 180: 'نص لفة' }
const number = (text?: string) => (text?.trim() ? Number(text) : undefined)
const formats = (...names: string[]): Field => ({
  name: 'format',
  label: 'الصيغة',
  type: 'choice',
  options: names.map((name) => [name, name.toUpperCase()]),
})
// Core reads the same forms, so nothing that it would refuse is ever sent.
const page = '(?:[\\d٠-٩۰-۹]{1,6}|last)'
const pagePart = `(?:${page}(?:\\s*[-–]\\s*${page}?)?|[-–]\\s*${page})`
const pageList = new RegExp(`^[\\s,،]*${pagePart}(?:\\s*[,،]\\s*${pagePart}?)*\\s*$`, 'i')
const time = /^\s*(?:[\d٠-٩۰-۹]{1,3}:)?(?:[\d٠-٩۰-۹]{1,4}:)?[\d٠-٩۰-۹]{1,6}(?:\.[\d٠-٩۰-۹]+)?\s*$/
const pages = (label: string, optional = false): Field => ({
  name: 'pages',
  label,
  type: 'text',
  hint: '1-3,5',
  ltr: true,
  optional,
  reads: pageList,
  wrong: 'اكتب أرقام الصفحات كذا: 1-3,5',
})
const moment = (name: string, label: string, hint: string): Field => ({
  name,
  label,
  type: 'text',
  hint,
  ltr: true,
  optional: true,
  reads: time,
  wrong: 'اكتب الوقت كذا: 1:30',
})

const tools: Tool[] = [
  {
    id: 'merge',
    label: 'ادمج في PDF',
    kinds: ['pdf', 'picture'],
    fields: [],
    step: () => ({ tool: 'merge' }),
    say: (_, files) => (files.length > 1 ? 'ادمج الملفات في PDF واحد' : 'حولها إلى PDF'),
  },
  {
    id: 'pages',
    label: 'اختر صفحات ورتبها',
    kinds: ['pdf'],
    fields: [pages('الصفحات اللي تبيها، بالترتيب')],
    step: ({ pages }) => (pages ? { tool: 'pages', pages } : null),
    say: ({ pages }) => `ابي بس الصفحات ${pages}`,
  },
  {
    id: 'delete_pages',
    label: 'احذف صفحات',
    kinds: ['pdf'],
    fields: [pages('الصفحات اللي تنحذف')],
    step: ({ pages }) => (pages ? { tool: 'delete_pages', pages } : null),
    say: ({ pages }) => `احذف الصفحات ${pages}`,
  },
  {
    id: 'rotate_pages',
    label: 'دور الصفحات',
    kinds: ['pdf'],
    fields: [turn, pages('الصفحات (خلها فاضية للكل)', true)],
    step: ({ turn, pages }) => ({ tool: 'rotate_pages', turn: Number(turn), pages: pages || undefined }),
    say: ({ turn, pages }) => `دور ${pages ? `الصفحات ${pages}` : 'كل الصفحات'} ${turned[turn!]}`,
  },
  {
    id: 'split',
    label: 'قسم الملف',
    kinds: ['pdf'],
    fields: [{ name: 'every', label: 'كم صفحة في كل ملف؟', type: 'number', min: 1, max: 100_000 }],
    step: ({ every }) => (number(every) ? { tool: 'split', every: number(every) } : null),
    say: ({ every }) => `قسم الملف، وعدد الصفحات في كل جزء: ${every}`,
  },
  {
    id: 'to_pictures',
    label: 'حول الصفحات إلى صور',
    kinds: ['pdf'],
    fields: [formats('jpg', 'png'), pages('الصفحات (خلها فاضية للكل)', true)],
    step: ({ format, pages }) => ({ tool: 'to_pictures', format, pages: pages || undefined }),
    say: ({ format, pages }) => `حول ${pages ? `الصفحات ${pages}` : 'الصفحات'} إلى صور ${format!.toUpperCase()}`,
  },
  {
    id: 'convert',
    label: 'غير صيغة الصورة',
    kinds: ['picture'],
    fields: [formats('jpg', 'png', 'webp', 'avif', 'gif', 'tiff')],
    step: ({ format }) => ({ tool: 'picture', format }),
    say: ({ format }) => `حول الصورة إلى ${format!.toUpperCase()}`,
  },
  {
    id: 'resize',
    label: 'غير مقاسها',
    kinds: ['picture'],
    fields: [
      { name: 'width', label: 'العرض', type: 'number', min: 1, max: 20_000, optional: true },
      { name: 'height', label: 'الطول', type: 'number', min: 1, max: 20_000, optional: true },
    ],
    step: ({ width, height }) =>
      number(width) || number(height) ? { tool: 'picture', width: number(width), height: number(height) } : null,
    say: ({ width, height }) =>
      `غير مقاس الصورة${width?.trim() ? `، العرض ${width}` : ''}${height?.trim() ? `، الطول ${height}` : ''}`,
  },
  {
    id: 'crop',
    label: 'قص الصورة',
    kinds: ['picture'],
    fields: [
      {
        name: 'shape',
        label: 'الشكل',
        type: 'choice',
        options: [
          ['1:1', 'مربع'],
          ['4:3', '4:3'],
          ['16:9', '16:9'],
          ['9:16', '9:16'],
        ],
      },
    ],
    step: ({ shape, box }) => ({ tool: 'picture', crop: box ? box.split(',').map(Number) : shape }),
    say: ({ shape, box }) => (box ? 'قص الصورة على الجزء اللي حددته' : `قص الصورة ${shape === '1:1' ? 'مربعة' : shape}`),
  },
  {
    id: 'turn',
    label: 'دور الصورة',
    kinds: ['picture'],
    fields: [turn],
    step: ({ turn }) => ({ tool: 'picture', turn: Number(turn) }),
    say: ({ turn }) => `دور الصورة ${turned[turn!]}`,
  },
  {
    id: 'cut',
    label: 'قص المقطع',
    kinds: ['recording'],
    fields: [
      moment('start', 'من', '0:00'),
      moment('end', 'إلى', '1:30'),
    ],
    step: ({ start, end }) => (start || end ? { tool: 'video', start: start || undefined, end: end || undefined } : null),
    say: ({ start, end }) => `قص المقطع${start ? ` من ${start}` : ' من البداية'}${end ? ` إلى ${end}` : ' إلى النهاية'}`,
  },
  {
    id: 'sound',
    label: 'طلع الصوت',
    kinds: ['recording'],
    fields: [formats('mp3', 'm4a', 'wav', 'ogg', 'flac')],
    step: ({ format }) => ({ tool: 'video', format }),
    say: ({ format }) => `طلع الصوت ${format!.toUpperCase()}`,
  },
  {
    id: 'video',
    label: 'غير صيغة الفيديو',
    kinds: ['recording'],
    fields: [
      formats('mp4', 'webm', 'gif'),
      {
        name: 'height',
        label: 'الجودة',
        type: 'choice',
        options: [
          ['', 'مثل ما هي'],
          ['1080', '1080'],
          ['720', '720'],
          ['480', '480'],
        ],
      },
    ],
    step: ({ format, height }) => ({ tool: 'video', format, height: number(height) }),
    say: ({ format, height }) => `حول الفيديو إلى ${format!.toUpperCase()}${height ? ` بجودة ${height}` : ''}`,
  },
  {
    id: 'turn_video',
    label: 'دور الفيديو',
    kinds: ['recording'],
    fields: [turn],
    step: ({ turn }) => ({ tool: 'video', turn: Number(turn) }),
    say: ({ turn }) => `دور الفيديو ${turned[turn!]}`,
  },
  {
    id: 'mute',
    label: 'شيل الصوت',
    kinds: ['recording'],
    fields: [],
    step: () => ({ tool: 'video', mute: true }),
    say: () => 'شيل الصوت من الفيديو',
  },
  {
    id: 'compress',
    label: 'صغر الحجم',
    kinds: ['pdf', 'picture', 'recording'],
    fields: [
      {
        name: 'level',
        label: 'الضغط',
        type: 'choice',
        options: [
          ['light', 'خفيف، والجودة تبقى زينة'],
          ['strong', 'قوي'],
        ],
      },
      { name: 'size', label: 'أو أكبر حجم بالميجا', type: 'number', min: 0.01, max: 4000, optional: true },
    ],
    step: ({ level, size }) => ({ tool: 'compress', level, size_mb: number(size) }),
    say: ({ level, size }) =>
      size?.trim() ? `صغر الحجم إلى ${size} MB أو أقل` : `صغر الحجم${level === 'strong' ? ' بضغط قوي' : ''}`,
  },
]

const start = (tool: Tool): Values =>
  Object.fromEntries(tool.fields.map((field) => [field.name, field.type === 'choice' ? field.options[0]![0] : '']))

/** Lets the user mark the part of a picture to keep. The edges are parts of its width and height. */
function CropBox({ path, box, onBox }: { path: string; box?: string; onBox: (box: string) => void }) {
  const [image, setImage] = useState('')
  const from = useRef<[number, number] | null>(null)
  useEffect(() => {
    let open = true
    core.call<Preview>('attachment_preview', { path, page: 0 }).then(
      (reply) => open && setImage(reply.image ?? ''),
      () => {}, // The shapes still work without the picture.
    )
    return () => {
      open = false
    }
  }, [path])
  const at = (event: PointerEvent<HTMLDivElement>): [number, number] => {
    const area = event.currentTarget.getBoundingClientRect()
    const part = (value: number) => Math.min(1, Math.max(0, value))
    return [part((event.clientX - area.left) / area.width), part((event.clientY - area.top) / area.height)]
  }
  /** The arrows move the part, and with Shift they change its size. */
  const byKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const way = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
    if (!way) return
    event.preventDefault()
    const now = box ? box.split(',').map(Number) : null
    if (!now) return onBox('0.1000,0.1000,0.9000,0.9000')
    const edges = [0, 1].map((axis) => {
      const [from, to] = [now[axis]!, now[axis + 2]!]
      const by = way[axis]! * 0.02
      if (event.shiftKey) return [from, Math.min(1, Math.max(from + 0.04, to + by))]
      const step = Math.min(1 - to, Math.max(-from, by))
      return [from + step, to + step]
    })
    onBox([edges[0]![0]!, edges[1]![0]!, edges[0]![1]!, edges[1]![1]!].map((edge) => edge.toFixed(4)).join(','))
  }
  if (!image) return null
  const [left, top, right, bottom] = (box ?? '').split(',').map(Number)
  return (
    <div
      className="cropper"
      dir="ltr"
      tabIndex={0}
      role="group"
      aria-label="الجزء اللي يبقى من الصورة. الأسهم تحركه، ومعها Shift تكبره وتصغره."
      onKeyDown={byKey}
      onPointerDown={(event) => {
        event.preventDefault()
        event.currentTarget.setPointerCapture?.(event.pointerId)
        from.current = at(event)
        onBox('')
      }}
      onPointerMove={(event) => {
        if (!from.current) return
        const [x, y] = from.current
        const [toX, toY] = at(event)
        // A shaking hand is not a choice.
        const large = Math.abs(toX - x) > 0.02 && Math.abs(toY - y) > 0.02
        const edges = [Math.min(x, toX), Math.min(y, toY), Math.max(x, toX), Math.max(y, toY)]
        onBox(large ? edges.map((edge) => edge.toFixed(4)).join(',') : '')
      }}
      onPointerUp={() => (from.current = null)}
      onPointerCancel={() => (from.current = null)}
    >
      <img src={image} alt="الصورة اللي تنقص" draggable={false} />
      {box && (
        <i style={{ left: `${left! * 100}%`, top: `${top! * 100}%`, width: `${(right! - left!) * 100}%`, height: `${(bottom! - top!) * 100}%` }} />
      )}
    </div>
  )
}

interface Props {
  files: Attachment[]
  busy: boolean
  /** Changes the order of the files, which matters when they are merged. */
  onOrder: (files: Attachment[]) => void
  onRun: (steps: EditStep[], message: string) => void
}

/** What can be done to the attached files. */
export function Tools({ files, busy, onOrder, onRun }: Props) {
  const kinds = new Set(files.map((file) => fileKind(file.name)))
  const offered = tools.filter((tool) => tool.kinds.some((kind) => kinds.has(kind)))
  const [chosen, setChosen] = useState('')
  const [values, setValues] = useState<Values>({})
  const tool = offered.find((item) => item.id === chosen)
  const mine = tool ? files.filter((file) => tool.kinds.includes(fileKind(file.name)!)) : []
  const isWrong = (field: Field) => field.type === 'text' && !!values[field.name]?.trim() && !field.reads.test(values[field.name]!)
  const step = tool && !tool.fields.some(isWrong) ? tool.step(values, mine) : null
  const set = (name: string, value: string) => setValues((all) => ({ ...all, [name]: value }))

  if (offered.length === 0) return <p className="muted tools">أرفق PDF أو صورة أو فيديو أو تسجيل، وتطلع لك أدواته هنا.</p>
  const move = (index: number, by: number) => {
    const next = [...files]
    const [file] = next.splice(index, 1)
    next.splice(index + by, 0, file!)
    onOrder(next)
  }
  return (
    <form
      className="tools"
      aria-label="أدوات الملفات"
      onSubmit={(event) => {
        event.preventDefault()
        if (step && !busy) onRun([step], tool!.say(values, mine))
      }}
    >
      <div className="picks">
        {offered.map((item) => (
          <button
            type="button"
            key={item.id}
            className={item === tool ? 'pick on' : 'pick'}
            aria-pressed={item === tool}
            onClick={() => {
              setChosen(item.id)
              setValues(start(item))
            }}
          >
            {item.id === 'merge' && mine.length < 2 && files.length < 2 ? 'حولها إلى PDF' : item.label}
          </button>
        ))}
      </div>
      {tool && (
        <div className="details">
          {tool.id === 'merge' && files.length > 1 && (
            <ol>
              {files.map((file, index) => (
                <li key={file.path}>
                  <bdi>{file.name}</bdi>
                  <button type="button" className="ib" disabled={index === 0} onClick={() => move(index, -1)} aria-label={`قدم ${file.name}`}>
                    ↑
                  </button>
                  <button type="button" className="ib" disabled={index === files.length - 1} onClick={() => move(index, 1)} aria-label={`أخر ${file.name}`}>
                    ↓
                  </button>
                </li>
              ))}
            </ol>
          )}
          {tool.id === 'crop' && mine.length === 1 && (
            <>
              <p className="muted">اسحب على الصورة، أو حرك الأسهم، عشان تحدد الجزء اللي يبقى. أو اختر شكل.</p>
              <CropBox path={mine[0]!.path} box={values.box} onBox={(box) => set('box', box)} />
            </>
          )}
          {tool.fields.map((field) =>
            field.type === 'choice' ? (
              <div key={field.name} role="radiogroup" aria-label={field.label} className="seg">
                {field.options.map(([value, label]) => (
                  <label key={value}>
                    <input
                      type="radio"
                      name={field.name}
                      checked={values[field.name] === value && !(field.name === 'shape' && values.box)}
                      onChange={() => setValues((all) => ({ ...all, [field.name]: value, box: '' }))}
                    />
                    <span>{label}</span>
                  </label>
                ))}
              </div>
            ) : (
              <label key={field.name} className="fld">
                <span>{field.label}</span>
                <input
                  type={field.type}
                  dir={field.type === 'number' || field.ltr ? 'ltr' : undefined}
                  placeholder={field.hint}
                  required={!field.optional}
                  {...(field.type === 'number' ? { min: field.min, max: field.max, step: 'any' } : { maxLength: 200 })}
                  value={values[field.name] ?? ''}
                  onChange={(event) => set(field.name, event.target.value)}
                  aria-invalid={isWrong(field)}
                />
                {isWrong(field) && field.type === 'text' && <small role="alert">{field.wrong}</small>}
              </label>
            ),
          )}
          <button type="submit" className="pri" disabled={busy || !step}>
            نفذ
          </button>
          {tool.kinds.includes('recording') && mine.some((file) => fileKind(file.name) === 'recording') && (
            <p className="muted">أدوات الفيديو والصوت تحتاج FFmpeg. إذا ما نزل عندك من قبل، ينزل الحين مرة وحدة بس (39 MB).</p>
          )}
        </div>
      )}
    </form>
  )
}
