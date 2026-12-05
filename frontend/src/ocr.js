import { createWorker, OEM, PSM } from 'tesseract.js'
import workerPath from 'tesseract.js/dist/worker.min.js?url'
import corePath from 'tesseract.js-core/tesseract-core-lstm.wasm.js?url'
import commonGlyphs from '../../batch/common_glyphs.txt?raw'
import { maxSearchGlyphs } from './search-limits.js'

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

function repairOverlappingBoxes(symbols, context) {
  if (!symbols.some((symbol, index) => index > 0 && symbols[index - 1].box.x1 > symbol.box.x0)) return symbols
  const left = Math.min(...symbols.map(({ box }) => box.x0))
  const right = Math.max(...symbols.map(({ box }) => box.x1))
  const top = Math.min(...symbols.map(({ box }) => box.y0))
  const bottom = Math.max(...symbols.map(({ box }) => box.y1))
  const width = right - left
  const height = bottom - top
  const pixels = context.getImageData(left, top, width, height).data
  const background = [pixels[0], pixels[1], pixels[2]]
  const blank = x => {
    for (let y = 0; y < height; y++) {
      const offset = (y * width + x - left) * 4
      if (pixels[offset + 3] > 0 && background.some((channel, i) => Math.abs(channel - pixels[offset + i]) > 60)) return false
    }
    return true
  }
  const boundaries = [left]
  for (let index = 1; index < symbols.length; index++) {
    const previous = symbols[index - 1].box
    const next = symbols[index].box
    let boundary = Math.min(right - 1, next.x0)
    if (previous.x1 <= next.x0) {
      boundary = Math.floor((previous.x1 + next.x0) / 2)
    } else {
      const min = Math.max(boundaries[index - 1] + 2, boundary - Math.round(height * 0.35))
      for (let x = boundary; x >= min; x--) {
        if (blank(x)) {
          boundary = x
          break
        }
      }
    }
    if (boundary <= boundaries[index - 1] || boundary >= right) return symbols
    boundaries.push(boundary)
  }
  boundaries.push(right)
  return symbols.map((symbol, index) => ({
    ...symbol, box: { x0: boundaries[index], x1: boundaries[index + 1], y0: top, y1: bottom },
  }))
}

export async function recognizeGlyphs(image) {
  pendingWorker ??= startWorker().catch(error => {
    pendingWorker = undefined
    throw error
  })
  const worker = await pendingWorker
  const isTextStrip = image.naturalWidth >= image.naturalHeight * 4
  const targetScale = isTextStrip ? Math.max(1, 100 / image.naturalHeight) : 1
  const scale = Math.min(targetScale, 2400 / Math.max(image.naturalWidth, image.naturalHeight))
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
  const context = canvas.getContext('2d')
  context.drawImage(image, 0, 0, canvas.width, canvas.height)
  const extractSymbols = data => (data.blocks ?? []).flatMap(block => block.paragraphs)
    .flatMap(paragraph => paragraph.lines).flatMap(line => {
      const lineSymbols = line.words.flatMap(word => word.symbols)
        .map(symbol => ({ glyph: symbol.text.trim().normalize('NFC'), box: symbol.bbox }))
        .filter(({ glyph, box }) => /^[가-힣]$/u.test(glyph) && box.x1 > box.x0 && box.y1 > box.y0)
      return repairOverlappingBoxes(lineSymbols, context)
    })
  const recognize = async mode => {
    const { data } = await worker.recognize(canvas, { tessedit_pageseg_mode: mode }, { blocks: true })
    return extractSymbols(data)
  }
  let symbols = await recognize(isTextStrip ? PSM.SINGLE_LINE : PSM.SINGLE_BLOCK)
  if (isTextStrip && symbols.filter(({ glyph }) => indexedGlyphs.has(glyph)).length < 2) {
    const alternate = await recognize(PSM.SINGLE_BLOCK)
    if (alternate.filter(({ glyph }) => indexedGlyphs.has(glyph)).length >
        symbols.filter(({ glyph }) => indexedGlyphs.has(glyph)).length) symbols = alternate
  }

  const manualSymbols = symbols.slice(0, maxSearchGlyphs)
  const indexedSymbols = symbols.filter(({ glyph }) => indexedGlyphs.has(glyph)).slice(0, maxSearchGlyphs)
  // Keep the original regions for corrections and include supported letters later in the image.
  const searchSymbols = [...new Set([...manualSymbols, ...indexedSymbols])]
  const parts = await Promise.all(searchSymbols.map(async ({ glyph, box }) => {
    const width = box.x1 - box.x0
    const height = box.y1 - box.y0
    const crop = document.createElement('canvas')
    crop.width = width
    crop.height = height
    crop.getContext('2d').drawImage(canvas, box.x0, box.y0, width, height, 0, 0, width, height)
    const file = await new Promise(resolve => crop.toBlob(resolve, 'image/png'))
    if (!file) throw new Error('Could not crop an OCR glyph')
    return { glyph, file, indexed: indexedGlyphs.has(glyph) }
  }))
  return { parts, total: symbols.length }
}
