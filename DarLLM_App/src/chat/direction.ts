/**
 * The direction for a piece of text. The browser's own `dir="auto"` looks only at
 * the first letter, so an Arabic sentence that opens with "ArrayList" would go left.
 */
export function textDirection(text: string): 'rtl' | 'ltr' | 'auto' {
  const arabic = text.match(/[\u0600-\u06FF\u0750-\u077F]/g)?.length ?? 0
  const latin = text.match(/[a-z]/gi)?.length ?? 0
  if (arabic + latin === 0) return 'auto'
  return arabic * 4 >= arabic + latin ? 'rtl' : 'ltr'
}
