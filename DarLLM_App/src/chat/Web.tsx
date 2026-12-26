import { core, type WebFound } from '../core'

/** What a search sends, in the same words here and in the settings. */
export const webAbout =
  'إذا احتاج سؤالك معلومة من النت، يكتب DarLLM كلمات بحث ويرسلها لخدمة Tavily، وهي تقرا الصفحات وترجع له كلامها. ممكن Tavily تحتفظ بكلمات البحث وتستخدمها. ملفاتك وذاكرتك ما تنرسل، بس سؤالك أو شي انقال قبله في المحادثة ممكن يدخل في كلمات البحث.'

/** Asks once, before anything leaves the device. */
export function WebAsk({ onAnswer }: { onAnswer: (yes: boolean) => void }) {
  return (
    <div className="tool web-ask" role="group" aria-label="البحث في النت">
      <b>تبي أبحث لك في النت؟</b>
      <p className="muted">{webAbout}</p>
      <div className="btns">
        <button type="button" className="pri" onClick={() => onAnswer(true)}>
          شغل البحث
        </button>
        <button type="button" className="sec" onClick={() => onAnswer(false)}>
          لا
        </button>
      </div>
    </div>
  )
}

/** The site of a page, which its own title cannot fake. */
function site(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

const why: Record<WebFound['state'], string> = {
  found: 'المصادر:',
  read: 'قريت هذي الصفحات قبل ما أجاوب. ما قارنتها ببعض، فتأكد من المهم:',
  nothing: 'بحثت وما لقيت مصدر يذكر الجواب بوضوح. هذي أقرب الصفحات:',
  offline: 'ما قدرت أوصل للنت، فهذا الجواب من المودل بدون بحث وممكن يغلط.',
  limit: 'وصلت حد البحث المجاني الحين، فهذا الجواب من المودل بدون بحث وممكن يغلط. تقدر ترفع الحد بمفتاح مجاني من الإعدادات.',
  key: 'خدمة البحث ما قبلت مفتاحك، فهذا الجواب من المودل بدون بحث وممكن يغلط. تأكد منه في الإعدادات.',
  failed: 'خدمة البحث ما ردت بشكل صحيح، فهذا الجواب من المودل بدون بحث وممكن يغلط.',
}

/** Where an answer comes from. The app writes this and not the model, which could make up a link. */
export function WebNote({ web }: { web: WebFound }) {
  const none = web.state === 'nothing' && web.sources.length === 0
  return (
    <div className="web">
      <p className="muted">
        {none
          ? 'بحثت وما لقيت شي عن هذا.'
          : web.single
            ? 'لقيت الجواب في موقع واحد بس، فتأكد منه:'
            : why[web.state] ?? why.failed}
      </p>
      {web.sources.length > 0 && (
        <ul>
          {web.sources.map(({ url, title }) => (
            <li key={url}>
              <a
                href={url}
                title={url}
                onClick={(event) => {
                  event.preventDefault()
                  if (/^https?:\/\//i.test(url)) core.openLink(url)
                }}
              >
                <bdi>{site(url)}</bdi>
                <span dir="auto">{title}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
      {web.queries.length > 0 && (
        <p className="muted">
          كلمات البحث: {web.queries.map((query, at) => <bdi key={query}>{at > 0 && '، '}«{query}»</bdi>)}
        </p>
      )}
    </div>
  )
}
