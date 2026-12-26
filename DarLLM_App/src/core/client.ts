/** What the screens need from Core. Tauri and the browser each implement it. */

export interface Conversation {
  id: string
  title: string
  /** The start of each of the user's last messages in it. */
  asked: string[]
  updated_at: string
  message_count: number
  current: boolean
}

/** Whether the user lets DarLLM search the web, and has a key of their own for it. */
export interface WebStatus {
  enabled: boolean
  has_key: boolean
}

/** How the search for an answer went. "read" is the phone, which reads the pages without checking them against each other. After the last four nothing was read. */
export interface WebFound {
  state: 'found' | 'read' | 'nothing' | 'offline' | 'limit' | 'key' | 'failed'
  /** What was sent. */
  queries: string[]
  sources: { url: string; title: string }[]
  /** Only one site, and not one known to be careful, states the answer. */
  single: boolean
}

export interface StoredMessage {
  role: string
  content: string
  web?: WebFound
  files?: Attachment[]
}

export interface ModelInfo {
  id: string
  name: string
  provider?: string
  /** Where its file is. Only models in the models folder can be deleted here. */
  source?: string
  capabilities: string[]
  /** `cloud`: an Ollama model that runs on Ollama's servers. */
  metadata?: { installed_size_gb?: number | null; cloud?: boolean }
}

/** A model from the list that DarLLM offers. */
export interface OfferedModel {
  id: string
  name: string
  maker: string
  about: string
  license: string
  license_url: string
  size: number
  vision: boolean
  /** Null when the device is unknown, or too small for a model that is here already. */
  fast: boolean | null
  best: boolean
  /** On our own list, so it answered our questions. `about` is the address of the others on Hugging Face. */
  tested: boolean
  /** Bytes on the disk. */
  done: number
  /** Its id once it can answer, also when Ollama brought it. */
  model_id: string | null
}

export type MediaKind = 'images' | 'listening' | 'voices'

/** A model for pictures, recordings or reading aloud. */
export interface MediaModel extends OfferedModel {
  kind: MediaKind
  /** The one that works, when several of its kind are here. */
  used: boolean
}

export interface MediaList {
  models: MediaModel[]
  job: ModelJob | null
}

/** The name of the model that works for each kind, or null when there is none. */
export type MediaStatus = Record<MediaKind, string | null>

export interface ModelJob {
  id: string
  kind: 'download' | 'add'
  total: number
  done: number
  state: 'running' | 'checking' | 'done' | 'paused' | 'failed'
  error: string | null
  speed: number
}

export interface ModelList {
  /** May DarLLM read the specs of this device? Null until the user answers. */
  allowed: boolean | null
  /** `chip` and `measured` come from the phone only: its name, and whether its speed is known. */
  device: { ram: number; gpu: string | null; gpu_memory: number; chip?: string | null; measured?: boolean } | null
  disk_free: number
  too_big: number
  models: OfferedModel[]
  job: ModelJob | null
}

/** Something in a service that the user may let the model read, such as a repository. */
export interface PluginSource {
  id: string
  private: boolean
  allowed: boolean
  /** Named by the user, so it can be removed. The account offers the others. */
  added: boolean
}

export interface PluginInfo {
  id: string
  name: string
  sign_in: {
    state: 'unavailable' | 'signed_out' | 'waiting' | 'signed_in'
    account: string | null
    /** What the user types on the page at `url`. */
    code: string | null
    url: string | null
    error: string | null
  }
  sources: PluginSource[]
  /** Where the user picks what the service shares with DarLLM. */
  choose_url: string | null
}

export type PluginAction = 'sign_in' | 'sign_out' | 'refresh' | 'allow' | 'block' | 'add' | 'remove'

export interface Memory {
  enabled: boolean
  profile: { name: string; university: string; major: string; language: string; notes: string }
}

export interface Storage {
  data_bytes: number
  disk_free_bytes: number
}

export interface ConfirmationRequest {
  capability_id: string
  confirmation_id: string
  description: string
  arguments: Record<string, unknown>
}

export interface Attachment {
  path: string
  name: string
}

/** How a file is shown. "none" carries the reason in `problem`. */
export interface Preview {
  kind: 'image' | 'pages' | 'text' | 'none'
  image?: string
  pages?: number
  text?: string
  problem?: string
}

export interface Progress {
  stage: string
  done: number
  total: number
  /** What is searched for now. Only in the "web" stage. */
  words?: string
  /** How the search went. Only in the "web_done" stage. */
  web?: WebFound
  /** Every step of the Agent's plan, sent again on each change. Only in the "agent" stage. */
  steps?: AgentStep[]
}

export type StepStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'blocked' | 'skipped'

export interface AgentStep {
  id: string
  /** What runs, as in an approval: "file:search", "skill:calculator". */
  target: string
  /** Its file, question or task. Empty when it depends on an earlier step. */
  detail: string
  status: StepStatus
}

export type StreamEvent =
  | { type: 'chunk'; text: string }
  /** What Core does before the answer. `total` is 0 when it is not known. */
  | { type: 'progress'; progress: Progress }
  /** What the answer brings besides its words, such as a picture. */
  | { type: 'files'; files: Attachment[] }
  | { type: 'confirm'; request: ConfirmationRequest }
  /** `cut` means the model ran out of room before it finished. */
  | { type: 'done'; cut: boolean }

export interface ChatRequest {
  /** Always named: Core forgets which one is open when it restarts. */
  conversationId: string
  message: string
  attachments: string[]
  confirmed: string[]
  mode: ChatMode
  /** What to do to the files. Only in the "edit" mode. */
  steps?: EditStep[]
}

/** An ordinary answer, a picture in one of three shapes, or a change to the attached files. */
export type ChatMode = 'auto' | 'image:square' | 'image:wide' | 'image:tall' | 'edit'

/** One change to files. Core knows the tools and what each one takes (app/edit/steps.py). */
export interface EditStep {
  tool: string
  [setting: string]: unknown
}

export class CoreError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message)
    this.name = 'CoreError'
  }
}

/** Whether a question can be answered now. Core decides, whichever engine is used. */
export interface EngineStatus {
  state: 'ready' | 'no_engine' | 'no_model'
  model: string | null
}

/** A newer DarLLM on its page in GitHub. It is here only after its signature was checked. */
export interface UpdateOffer {
  version: string
  /** What is new, in Markdown. */
  notes: string
  size: number
  /** False when this Windows or Android is older than the new version needs. */
  runs: boolean
  done: number
  state: 'waiting' | 'running' | 'ready'
}

export interface UpdateStatus {
  /** The version that is running. */
  version: string
  page: string
  /** False for a copy that is run from the project's folder. It can only be told. */
  installs: boolean
  offer: UpdateOffer | null
}

export interface Updates {
  status(): Promise<UpdateStatus>
  /** Asks the page. Rejects when there is no internet, or when what is there is not signed by us. */
  check(): Promise<UpdateStatus>
  /** Resolves when it is ready or was stopped. What arrived is kept. */
  download(): Promise<void>
  stop(): Promise<void>
  /** On Windows the app closes and the new one opens, with `kept` in its localStorage. A phone asks the user first. */
  install(kept: Record<string, string>): Promise<void>
}

export interface CoreClient {
  /** A phone keeps its own core and has less: a chat and its models, without files or plugins. */
  readonly phone: boolean
  /** Starts Core when it is not running yet. Safe to call again. */
  start(): Promise<void>
  call<T>(method: CoreMethod, params?: Record<string, unknown>): Promise<T>
  /** Resolves when the stream ends or is aborted; rejects with CoreError. */
  stream(request: ChatRequest, onEvent: (event: StreamEvent) => void, signal: AbortSignal): Promise<void>
  readonly canAttach: boolean
  pickAttachments(): Promise<Attachment[]>
  /** Files dropped on the window. Returns an unsubscribe function. */
  onDrop(listener: (files: Attachment[]) => void, onError: (error: CoreError) => void): () => void
  discardAttachments(paths: string[]): Promise<void>
  /** Files that were sent stay, so the conversation can show them later. */
  keepAttachments(paths: string[]): Promise<void>
  /** Opens an attached file in the program the system uses for its type. */
  openAttachment(path: string): Promise<void>
  /** Lets the user choose where a copy goes. False when they changed their mind. */
  saveAttachment(path: string): Promise<boolean>
  openLink(url: string): void
  readonly canOpen: boolean
  /** Opens the base prompt file, the data folder or the models folder in the system's own app. */
  openPlace(place: 'prompt' | 'data' | 'models'): Promise<void>
  /** Lets the user choose the files of a model and brings them in. False when they chose nothing. */
  addModelFiles(): Promise<boolean>
  /** `choice` is null when it follows the system, `shown` is what that comes to, and `sheet` is the colour of the page. */
  setWindowTheme(choice: 'light' | 'dark' | null, shown: 'light' | 'dark', sheet: string): void
  /** The colour of the app's icon now. null where it cannot change. */
  appIcon(): Promise<string | null>
  /** Gives the icon another colour and opens the app again, which is when the system shows it. `kept` is put back into localStorage. */
  restartWithIcon(colour: string, kept: Record<string, string>): Promise<void>
  /** Not in a browser, where there is no app to update. */
  readonly updates?: Updates
  /** Calls back when Android's back button is pressed. Returns an unsubscribe function. */
  onBack(listener: () => void): () => void
}

/** Everything the screens may ask for. The window allows the same list (src-tauri/src/desktop.rs). */
export const CORE_METHODS = [
  'health',
  'engine_status',
  'main_model',
  'refresh_models',
  'models',
  'set_main_model',
  'model_list',
  'search_models',
  'model_job',
  'allow_device_specs',
  'download_model',
  'pause_download',
  'discard_download',
  'remove_model_file',
  'media_status',
  'media_list',
  'download_media',
  'pause_media',
  'discard_media',
  'remove_media',
  'choose_media',
  'speak',
  'keep_picture',
  'plugins',
  'plugin_action',
  'memory',
  'save_memory',
  'web_search',
  'set_web_search',
  'reload_base_prompt',
  'storage',
  'attachment_preview',
  'new_chat',
  'conversations',
  'current_chat',
  'delete_chat',
] as const

export type CoreMethod = (typeof CORE_METHODS)[number]

/** What the phone's core does not answer. Nothing on a phone may ask for these. */
export const DESKTOP_ONLY: readonly CoreMethod[] = [
  'media_status',
  'media_list',
  'download_media',
  'pause_media',
  'discard_media',
  'remove_media',
  'choose_media',
  'speak',
  'keep_picture',
  'plugins',
  'plugin_action',
  'reload_base_prompt',
  'attachment_preview',
]

/** Turns one line of Core's NDJSON stream into an event. */
export function parseStreamLine(line: string): StreamEvent {
  let value: unknown
  try {
    value = JSON.parse(line)
  } catch {
    throw new CoreError('bad_stream', 'Core sent a line that is not JSON.')
  }
  const event = value as {
    chunk?: unknown
    done?: unknown
    cut?: unknown
    error?: Omit<ConfirmationRequest, 'arguments'> & Partial<ConfirmationRequest> & { code?: string; error?: string }
    progress?: Partial<Progress> & { files?: Attachment[] }
  }
  if (typeof event?.chunk === 'string') return { type: 'chunk', text: event.chunk }
  if (event?.progress) {
    const { stage, done, total, steps, files, words, web } = event.progress
    if (Array.isArray(files)) return { type: 'files', files }
    const progress: Progress = { stage: String(stage), done: Number(done) || 0, total: Number(total) || 0 }
    if (Array.isArray(steps)) progress.steps = steps
    if (typeof words === 'string') progress.words = words
    if (web) progress.web = web
    return { type: 'progress', progress }
  }
  if (event?.done === true) return { type: 'done', cut: event.cut === true }
  if (event?.error) {
    if (event.error.code === 'confirmation_required') {
      const { capability_id, confirmation_id, description } = event.error
      return {
        type: 'confirm',
        request: { capability_id, confirmation_id, description, arguments: event.error.arguments ?? {} },
      }
    }
    throw new CoreError(event.error.code ?? 'core_error', event.error.error ?? 'Core failed.')
  }
  throw new CoreError('bad_stream', 'Core sent an unknown stream event.')
}
