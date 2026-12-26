import { isTauri } from '@tauri-apps/api/core'
import { browserClient } from './browser'
import type { CoreClient } from './client'
import { phoneClient, tauriClient } from './tauri'

export const core: CoreClient = !isTauri() ? browserClient : /Android/.test(navigator.userAgent) ? phoneClient : tauriClient
export * from './client'
