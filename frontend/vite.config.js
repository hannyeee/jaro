import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { createRequire } from 'node:module'
import { createReadStream, readFileSync } from 'node:fs'

const require = createRequire(import.meta.url)
const language = require.resolve('@tesseract.js-data/kor/4.0.0_best_int/kor.traineddata.gz')
const languageAsset = 'assets/ocr/kor.traineddata.gz'

function koreanLanguage() {
  return {
    name: 'korean-ocr-language',
    configureServer(server) {
      server.middlewares.use('/' + languageAsset, (_, response) => {
        response.setHeader('Content-Type', 'application/gzip')
        createReadStream(language).pipe(response)
      })
    },
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: languageAsset, source: readFileSync(language) })
    },
  }
}

export default defineConfig({
  plugins: [vue(), koreanLanguage()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
