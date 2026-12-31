import { useState } from 'react'
import { core, type ModelJob, type OfferedModel } from './core'
import { duration, explain, size } from './text'

export const isRunning = (job: ModelJob | null) => job?.state === 'running' || job?.state === 'checking'

export function Progress({ job, done, total }: { job: ModelJob | null; done: number; total: number }) {
  const left = job?.speed ? (total - done) / job.speed : 0
  return (
    <div className="prog">
      <progress max={total} value={done} aria-label="التقدم" />
      <span className="muted">
        {job?.state === 'checking' ? (
          'أتأكد من اللي نزل قبل…'
        ) : (
          <>
            <bdi>{size(done)}</bdi> من <bdi>{size(total)}</bdi>
            {left > 0 && `، باقي ${duration(left)}`}
          </>
        )}
      </span>
    </div>
  )
}

/** Asks before a download that may be too big for a device whose specs were not read. */
function Weigh({ memory, busy, onRead, onDownload, onLeave }: { memory: number; busy: boolean; onRead: () => void; onDownload: () => void; onLeave: () => void }) {
  return (
    <div className="tool weigh" role="group" aria-label="المودل ثقيل">
      <b>هذا مودل ثقيل، خلني أتأكد أول</b>
      <p>
        يحتاج حوالي <bdi>{size(memory)}</bdi> من ذاكرة الجهاز والكرت مع بعض، وإذا ما كفت يعلق الجهاز وهو يرد. إذا سمحت أقرا مواصفات جهازك، أعرض لك اللي يناسبه. المعلومات ما تطلع من جهازك.
      </p>
      <div className="btns">
        <button type="button" className="pri" autoFocus disabled={busy} onClick={onRead}>
          اسمح وشف اللي يناسبني
        </button>
        <button type="button" className="sec" disabled={busy} onClick={onDownload}>
          نزله على كل حال
        </button>
        <button type="button" className="sec" onClick={onLeave}>
          خلاص
        </button>
      </div>
    </div>
  )
}

/** Deletes after a second press. */
function Remove({ name, busy, onRemove }: { name: string; busy: boolean; onRemove: () => void }) {
  const [asking, setAsking] = useState(false)
  if (!asking) {
    return (
      <button type="button" className="sec" disabled={busy} aria-label={`احذف ${name}`} onClick={() => setAsking(true)}>
        احذف
      </button>
    )
  }
  return (
    <span className="sure">
      <button type="button" className="sec bad" disabled={busy} onClick={onRemove}>
        احذفه من الجهاز
      </button>
      <button type="button" className="sec" onClick={() => setAsking(false)}>
        لا، خله
      </button>
    </span>
  )
}

interface OfferProps {
  model: OfferedModel
  job: ModelJob | null
  /** Whether it is the one that works now, and how to say so. */
  used: boolean
  usedText: string
  /** Instead of the usual words for a model that is slow here. */
  slowText?: string
  busy: boolean
  blocked: boolean
  onDownload: () => void
  /** Allows reading the specs. Only given while they are not read. */
  onRead?: () => void
  onPause: () => void
  onDiscard: () => void
  onUse: () => void
  onRemove?: () => void
}

export function Offer({ model, job, used, usedText, slowText, busy, blocked, onDownload, onRead, onPause, onDiscard, onUse, onRemove }: OfferProps) {
  const [weighing, setWeighing] = useState(false)
  const running = isRunning(job)
  const started = model.done > 0 && !model.model_id
  const ask = !!onRead && !!model.heavy && !!model.memory && !started
  return (
    <li className="offer">
      <div className="what">
        <h3>
          <bdi>{model.name}</bdi>
          {model.best && <span className="tag">الأنسب لجهازك</span>}
        </h3>
        {model.tested ? (
          <p>{model.about}</p>
        ) : (
          <p className="muted">
            ما جربناه. نشره <bdi>{model.maker}</bdi> في Hugging Face.
          </p>
        )}
        <p className="muted">
          <bdi>{size(model.size)}</bdi>
          {model.fast === true && '، سريع على جهازك'}
          {model.fast === false && (slowText ?? '، يشتغل على جهازك بس أبطأ')}
          {model.heavy && !!model.memory && (
            <>
              {onRead ? '، ثقيل، يحتاج ذاكرة حوالي ' : '، أكبر من جهازك ويعلق وهو يرد، يحتاج ذاكرة حوالي '}
              <bdi>{size(model.memory)}</bdi>
            </>
          )}
          {model.vision && '، يشوف الصور'}
          {model.tested && (
            <>
              ، من <bdi>{model.maker}</bdi>
            </>
          )}
          {'، رخصة '}
          <button type="button" className="ln" onClick={() => core.openLink(model.license_url)}>
            <bdi>{model.license}</bdi>
          </button>
        </p>
        {(running || started) && <Progress job={job} done={running ? job!.done : model.done} total={model.size} />}
        {job?.state === 'failed' && job.error && (
          <p className="fail" role="alert">
            {explain({ code: job.error, message: job.error })}
          </p>
        )}
      </div>
      <div className="btns">
        {running ? (
          <button type="button" className="sec" disabled={busy} onClick={onPause}>
            وقف مؤقتًا
          </button>
        ) : model.model_id ? (
          <>
            {used ? (
              <span className="muted">{usedText}</span>
            ) : (
              <button type="button" className="pri" disabled={busy} onClick={onUse}>
                استخدمه
              </button>
            )}
            {onRemove && <Remove name={model.name} busy={busy} onRemove={onRemove} />}
          </>
        ) : (
          <>
            <button type="button" className={model.best ? 'pri' : 'sec'} disabled={busy || blocked} onClick={ask ? () => setWeighing(true) : onDownload}>
              {started ? 'كمل التنزيل' : 'نزله'}
            </button>
            {started && (
              <button type="button" className="sec" disabled={busy} onClick={onDiscard}>
                احذف اللي نزل
              </button>
            )}
          </>
        )}
      </div>
      {weighing && ask && !running && (
        <Weigh
          memory={model.memory!}
          busy={busy || blocked}
          onRead={onRead}
          onDownload={() => {
            setWeighing(false)
            onDownload()
          }}
          onLeave={() => setWeighing(false)}
        />
      )}
    </li>
  )
}
