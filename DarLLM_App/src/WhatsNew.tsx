import { useState } from 'react'
import { core } from './core'
import { Dialog } from './Dialog'
import { NEWS_VERSION, news } from './news'
import { AGREED } from './Terms'

/** Where it is stored for which version the user saw what is new. */
export const NEWS_SEEN = 'news.seen'

/** Who starts with this version has no older one to compare it with. Call it before the terms are stored. */
export function skipNewsIfFirst() {
  if (!localStorage.getItem(AGREED)) localStorage.setItem(NEWS_SEEN, NEWS_VERSION)
}

/** Open by itself at the first start of a new version, until the user closes it. */
export function useNews() {
  const [open, setOpen] = useState(() => localStorage.getItem(NEWS_SEEN) !== NEWS_VERSION)
  return {
    open,
    show: () => setOpen(true),
    close: () => {
      localStorage.setItem(NEWS_SEEN, NEWS_VERSION)
      setOpen(false)
    },
  }
}

export function NewsWindow({ onClose }: { onClose: () => void }) {
  return (
    <Dialog label="وش الجديد" onClose={onClose}>
      {(close) => (
        <div className="vbox upd">
          <header>
            <b>
              وش الجديد في <bdi>DarLLM {NEWS_VERSION}</bdi>
            </b>
          </header>
          <div className="vscr terms" tabIndex={0}>
            {news(core.phone).map(({ title, text }) => (
              <section key={title}>
                <h2>{title}</h2>
                <p>{text}</p>
              </section>
            ))}
          </div>
          <footer>
            <div className="btns">
              <button type="button" className="pri" onClick={close}>
                تمام
              </button>
            </div>
          </footer>
        </div>
      )}
    </Dialog>
  )
}
