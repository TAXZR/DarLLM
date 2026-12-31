/** Finds the code of a computer in a photo. Everything happens on the phone. */

/** A camera takes far more dots than the code has. Small is fast and often enough, and large helps when it is far away. */
const SIZES = [700, 1200, 2000]

export async function readCode(photo: Blob): Promise<string | null> {
  const { default: jsQR } = await import('jsqr')
  const whole = await createImageBitmap(photo)
  try {
    const canvas = document.createElement('canvas')
    const pen = canvas.getContext('2d', { willReadFrequently: true })
    if (!pen) return null
    for (const size of SIZES) {
      const scale = Math.min(1, size / Math.max(whole.width, whole.height))
      canvas.width = Math.round(whole.width * scale)
      canvas.height = Math.round(whole.height * scale)
      pen.imageSmoothingQuality = 'high'
      pen.drawImage(whole, 0, 0, canvas.width, canvas.height)
      const { data, width, height } = pen.getImageData(0, 0, canvas.width, canvas.height)
      const found = jsQR(data, width, height)
      if (found?.data) return found.data
      if (scale === 1) break
    }
    return null
  } finally {
    whole.close()
  }
}
