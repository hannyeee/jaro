import { createWorker, OEM, PSM } from 'tesseract.js'
import workerPath from 'tesseract.js/dist/worker.min.js?url'
import corePath from 'tesseract.js-core/tesseract-core-lstm.wasm.js?url'
import commonGlyphs from '../../batch/common_glyphs.txt?raw'

let pendingWorker
const indexedGlyphs = new Set(commonGlyphs.trim().split(/\s+/u))

async function startWorker() {
  const worker = await createWorker('kor', OEM.LSTM_ONLY, {
    workerPath,
    corePath,
    langPath: new URL(`${import.meta.env.BASE_URL}assets/ocr/`, location.origin).href,
  })
  await worker.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_BLOCK })
  return worker
}

export async function recognizeGlyphs(image) {
  pendingWorker ??= startWorker().catch(error => {
    pendingWorker = undefined
    throw error
  })
  const worker = await pendingWorker
  const scale = Math.min(1, 1800 / Math.max(image.naturalWidth, image.naturalHeight))
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
  const context = canvas.getContext('2d')
  context.drawImage(image, 0, 0, canvas.width, canvas.height)
  const { data } = await worker.recognize(canvas, {}, { blocks: true })
  const symbols = (data.blocks ?? []).flatMap(block => block.paragraphs)
    .flatMap(paragraph => paragraph.lines).flatMap(line => line.words)
    .flatMap(word => word.symbols)
    .map(symbol => ({ glyph: symbol.text.trim().normalize('NFC'), box: symbol.bbox }))
    .filter(({ glyph, box }) => /^[가-힣]$/u.test(glyph) && box.x1 > box.x0 && box.y1 > box.y0)

  const supported = symbols.filter(({ glyph }) => indexedGlyphs.has(glyph))
  const parts = await Promise.all(supported.slice(0, 6).map(async ({ glyph, box }) => {
    const width = box.x1 - box.x0
    const height = box.y1 - box.y0
    const crop = document.createElement('canvas')
    crop.width = width
    crop.height = height
    crop.getContext('2d').drawImage(canvas, box.x0, box.y0, width, height, 0, 0, width, height)
    const file = await new Promise(resolve => crop.toBlob(resolve, 'image/png'))
    if (!file) throw new Error('Could not crop an OCR glyph')
    return { glyph, file }
  }))
  return { parts, total: symbols.length }
}
