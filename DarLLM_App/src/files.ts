/** The kinds of files that Core has tools for (app/core/file_types.py has the same lists). */
export type FileKind = 'pdf' | 'picture' | 'recording'

const pictures = new Set(['png', 'jpg', 'jpeg', 'webp', 'bmp', 'gif', 'heic', 'heif', 'avif', 'tif', 'tiff'])
const recordings = new Set([
  ...['mp3', 'wav', 'm4a', 'aac', 'ogg', 'oga', 'opus', 'flac', 'wma', 'amr', '3gp'],
  ...['mp4', 'm4v', 'mov', 'mkv', 'webm', 'avi', 'wmv'],
])

export function fileKind(name: string): FileKind | null {
  const ending = name.slice(name.lastIndexOf('.') + 1).toLowerCase()
  return ending === 'pdf' ? 'pdf' : pictures.has(ending) ? 'picture' : recordings.has(ending) ? 'recording' : null
}
