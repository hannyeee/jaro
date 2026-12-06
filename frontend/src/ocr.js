import { createWorker, OEM, PSM } from 'tesseract.js'
import workerPath from 'tesseract.js/dist/worker.min.js?url'
import corePath from 'tesseract.js-core/tesseract-core-lstm.wasm.js?url'
import commonGlyphs from '../../batch/common_glyphs.txt?raw'
import { maxSearchGlyphs } from './search-limits.js'

let pendingWorker
const indexedGlyphs = new Set(commonGlyphs.trim().split(/\s+/u))
const minimumConfidence = 70

function median(values) {
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.floor(sorted.length / 2)]
}

function sampleBodySymbols(lines) {
  const nonempty = lines.filter(line => line.length)
  const body = nonempty.filter(line => line.length >= 5)
  const height = median(body.flatMap(line => line.map(({ box }) => box.y1 - box.y0)))
  const eligible = (body.length >= 3
    ? body.filter(line => {
      const lineHeight = median(line.map(({ box }) => box.y1 - box.y0))
      return lineHeight >= height * 0.65 && lineHeight <= height * 1.45
    })
    : nonempty)
    .map(line => line.filter(symbol => symbol.reliable && indexedGlyphs.has(symbol.glyph))
      .sort((a, b) => b.confidence - a.confidence))
    .filter(line => line.length)
  const sample = []
  const used = new Set()
  const pick = line => {
    const symbol = line.find(item => !sample.includes(item) && !used.has(item.glyph))
      ?? line.find(item => !sample.includes(item))
    if (!symbol) return
    sample.push(symbol)
    used.add(symbol.glyph)
  }
  if (eligible.length >= maxSearchGlyphs) {
    for (let i = 0; i < maxSearchGlyphs; i++) {
      pick(eligible[Math.floor((i + 0.5) * eligible.length / maxSearchGlyphs)])
    }
    return sample
  }
  while (sample.length < maxSearchGlyphs) {
    const before = sample.length
    for (const line of eligible) {
      pick(line)
      if (sample.length === maxSearchGlyphs) break
    }
    if (before === sample.length) break
  }
  return sample
}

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
  const unsafe = new Set()
  for (let index = 1; index < symbols.length; index++) {
    const previous = symbols[index - 1].box
    const next = symbols[index].box
    let boundary = Math.min(right - 1, next.x0)
    if (previous.x1 <= next.x0) {
      boundary = Math.floor((previous.x1 + next.x0) / 2)
    } else {
      const min = Math.max(boundaries[index - 1] + 2, boundary - Math.round(height * 0.35))
      let separated = false
      for (let x = boundary; x >= min; x--) {
        if (blank(x)) {
          boundary = x
          separated = true
          break
        }
      }
      if (!separated) {
        unsafe.add(index - 1)
        unsafe.add(index)
      }
    }
    if (boundary <= boundaries[index - 1] || boundary >= right) {
      return symbols.map((symbol, i) => ({
        ...symbol,
        reliable: symbol.reliable && !(
          (i > 0 && symbols[i - 1].box.x1 > symbol.box.x0) ||
          (i < symbols.length - 1 && symbol.box.x1 > symbols[i + 1].box.x0)
        ),
      }))
    }
    boundaries.push(boundary)
  }
  boundaries.push(right)
  return symbols.map((symbol, index) => ({
    ...symbol, reliable: symbol.reliable && !unsafe.has(index),
    box: { x0: boundaries[index], x1: boundaries[index + 1], y0: top, y1: bottom },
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
  const extractLines = data => (data.blocks ?? []).flatMap(block => block.paragraphs)
    .flatMap(paragraph => paragraph.lines).map((line, lineNumber) => {
      const lineSymbols = line.words.flatMap(word => word.symbols)
        .map(({ text, bbox: box, confidence }) => ({
          glyph: text.trim().normalize('NFC'), box, confidence, lineNumber,
        }))
        .filter(({ glyph, box }) => /^[가-힣]$/u.test(glyph) && box.x1 > box.x0 && box.y1 > box.y0)
        .map(symbol => {
          const { box, confidence } = symbol
          const width = box.x1 - box.x0
          const height = box.y1 - box.y0
          return {
            ...symbol,
            reliable: confidence >= minimumConfidence && height >= 8 &&
              width >= height * 0.28 && width <= height * 1.8 &&
              box.x0 > 0 && box.y0 > 0 && box.x1 < canvas.width && box.y1 < canvas.height,
          }
        })
      return repairOverlappingBoxes(lineSymbols, context)
    })
  const recognize = async mode => {
    const { data } = await worker.recognize(canvas, { tessedit_pageseg_mode: mode }, { blocks: true })
    return extractLines(data)
  }
  let lines = await recognize(isTextStrip ? PSM.SINGLE_LINE : PSM.AUTO)
  let sampled = sampleBodySymbols(lines)
  if (sampled.length < 2) {
    const alternate = await recognize(PSM.SINGLE_BLOCK)
    const alternateSample = sampleBodySymbols(alternate)
    if (alternateSample.length > sampled.length) {
      lines = alternate
      sampled = alternateSample
    }
  }

  const symbols = lines.flat()
  const manualSymbols = symbols.slice(0, maxSearchGlyphs)
  const picked = new Set(sampled)
  const searchSymbols = [...new Set([...manualSymbols, ...sampled])]
  const parts = await Promise.all(searchSymbols.map(async symbol => {
    const { glyph, box, lineNumber } = symbol
    const width = box.x1 - box.x0
    const height = box.y1 - box.y0
    const crop = document.createElement('canvas')
    crop.width = width
    crop.height = height
    crop.getContext('2d').drawImage(canvas, box.x0, box.y0, width, height, 0, 0, width, height)
    const file = await new Promise(resolve => crop.toBlob(resolve, 'image/png'))
    if (!file) throw new Error('Could not crop an OCR glyph')
    return { glyph, file, indexed: picked.has(symbol), lineNumber }
  }))
  return { parts, total: symbols.length }
}
