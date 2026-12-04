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
  await worker.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_CHAR })
  return worker
}

export async function recognizeGlyph(file) {
  pendingWorker ??= startWorker().catch(error => {
    pendingWorker = undefined
    throw error
  })
  const worker = await pendingWorker
  const { data } = await worker.recognize(file)
  const glyph = data.text.trim().normalize('NFC')
  return indexedGlyphs.has(glyph) ? glyph : ''
}
