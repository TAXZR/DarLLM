import type { AgentStep } from '../core/client'
import { operationName, stepState, visible } from '../text'

export const stepsDone = (steps: AgentStep[]) => steps.filter((step) => step.status === 'succeeded').length

const marks: Partial<Record<AgentStep['status'], string>> = { succeeded: 'done', failed: 'bad' }

interface Props {
  steps: AgentStep[]
  /** The answer is still being made. */
  live: boolean
  open: boolean
  onClose: () => void
}

/** The Agent's plan beside the conversation. It stays in the page when closed, so it can slide. */
export function StepsPanel({ steps, live, open, onClose }: Props) {
  return (
    <section className={open ? 'work open' : 'work'} aria-label="خطوات المهمة" inert={!open}>
      <div className="wk">
        <header>
          <h2>خطوات المهمة</h2>
          <button type="button" className="ib x" onClick={onClose} aria-label="سكر الخطوات">
            ×
          </button>
        </header>
        <div className="pr">
          <i style={{ transform: `scaleX(${steps.length ? stepsDone(steps) / steps.length : 0})` }} />
        </div>
        <ol className="sts">
          {steps.map((step) => (
            <li key={step.id} className={marks[step.status] ?? (step.status === 'running' && live ? 'now' : '')}>
              <svg viewBox="0 0 32 32" aria-hidden="true">
                <circle cx="16" cy="16" r="13" />
                <path d={step.status === 'failed' ? 'M11 11l10 10M21 11L11 21' : 'M10 16.5l4 4 8-9'} />
              </svg>
              <div>
                <bdi>{operationName(step.target)}</bdi>
                {step.detail && (
                  <small className="what" dir="auto">
                    {visible(step.detail)}
                  </small>
                )}
                <small>{stepState(step.status, live)}</small>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}
