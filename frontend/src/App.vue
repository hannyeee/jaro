<script setup>
import emptyMascot from './assets/empty-mascot.svg'
import searchMascot from './assets/search-mascot.svg'
import { computed, nextTick, onBeforeUnmount, ref, shallowRef } from 'vue'
import { maxSearchGlyphs } from './search-limits.js'

const maxSize = 10 * 1024 * 1024
const supportedTypes = new Set(['image/png', 'image/jpeg', 'image/webp'])
const sampleGlyph = '가'
const glyphInput = ref('')
const ocrStatus = ref('')
const resultGlyph = ref('')
const longDocument = ref(false)
const candidateText = computed(() => longDocument.value
  ? '내가 찾던 글꼴이 이 글꼴인가, 아닌가?\n이 글꼴이 저 글꼴 같고, 저 글꼴이 그 글꼴 같다.'
  : '내가 찾던 글꼴이 이 글꼴인가, 아닌 글꼴인가')
const candidates = shallowRef([])
const searchError = ref("")
const resumeSearch = shallowRef(null)
const failureReason = ref('')
const feedbackConsent = ref(false)
const suggestedFamily = ref('')
const feedbackStatus = ref('')
const sendingFeedback = ref(false)
const resultRating = ref('')
const ratingStatus = ref('')

const imageInput = ref(null)
const chooseButton = ref(null)
const replaceButton = ref(null)
const previewImage = ref(null)
const uploadTitle = ref(null)
const workspace = ref(null)
const selection = shallowRef(null)
const error = ref('')
const announcement = ref('')
const scanning = ref(false)
const dismissing = ref(false)
const dragDepth = ref(0)
let selectionRequest = 0
let glyphRevision = 0
let activeSearch
let removalAnimation
let glyphRegions = []
let glyphAnalysis

function isDocumentImage(image) {
  const ratio = image.naturalWidth / image.naturalHeight
  return ratio >= 4 || (image.naturalHeight >= 600 && ratio <= 1.2)
}

const showCandidates = computed(() => candidates.value.length > 0 && !scanning.value)
const weakMatch = computed(() => showCandidates.value && Number.isFinite(candidates.value[0]?.similarity) && candidates.value[0].similarity < 0.35)
const showFeedback = computed(() => selection.value && !scanning.value && (failureReason.value || weakMatch.value))
const resultStatus = computed(() => {
  if (failureReason.value) return ['찾으시는 서체를 확인하지 못했어요', searchError.value || '글자를 읽지 못했어요. 직접 입력하거나 더 선명한 이미지로 다시 시도해 주세요.']
  if (resumeSearch.value) return ['아직 검색 결과가 준비되지 않았어요', searchError.value]
  if (searchError.value) return ['검색할 수 없어요', searchError.value]
  return ['아직 표시할 후보가 없어요', '한글이 담긴 이미지를 올리면 바로 검색해요.']
})

async function requestJson(url, options) {
  const response = await fetch(url, options)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const error = new Error(typeof body?.detail === 'string' ? body.detail : '글꼴 검색에 실패했어요.')
    error.status = response.status
    throw error
  }
  return body
}

function requestSearch(url, form, signal) {
  return requestJson(url, { method: 'POST', body: form, signal })
}

function waitToPoll(signal) {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted()
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel)
      resolve()
    }, 1000)
    function cancel() {
      clearTimeout(timer)
      reject(signal.reason)
    }
    signal.addEventListener('abort', cancel, { once: true })
  })
}

async function requestJob(form, { key, jobs, multi = false, signal }) {
  let jobId = jobs.get(key)
  if (!jobId) {
    const suffix = multi ? '/multi' : ''
    try {
      const accepted = await requestSearch('/api/search/jobs' + suffix, form, signal)
      jobId = accepted.job_id
      jobs.set(key, jobId)
    } catch (error) {
      if (error.status === 404) return requestSearch('/api/search' + suffix, form, signal)
      throw error
    }
  }

  const deadline = AbortSignal.timeout(120_000)
  const pollSignal = AbortSignal.any([signal, deadline])
  try {
    while (true) {
      const job = await requestJson('/api/search/jobs/' + encodeURIComponent(jobId), { signal: pollSignal })
      if (job.status === 'succeeded') return job.result
      if (job.status === 'failed') {
        const error = new Error(job.error.message)
        error.status = job.error.status_code
        throw error
      }
      await waitToPoll(pollSignal)
    }
  } catch (error) {
    if (deadline.aborted && !signal.aborted) {
      const timeout = new Error('잠시 후 같은 검색의 상태를 다시 확인할 수 있어요.')
      timeout.pollTimedOut = true
      throw timeout
    }
    if (error.status === 404) error.status = 410
    throw error
  }
}

function requestFont(part, signal, jobs) {
  const { file, glyph } = part
  const form = new FormData()
  form.append('image', file)
  if (glyph) form.append('glyph', glyph)
  return requestJob(form, { key: part, jobs, signal })
}

function requestMultipleFonts(parts, signal, jobs) {
  const form = new FormData()
  for (const { file, glyph } of parts) {
    form.append('image', file)
    form.append('glyph', glyph)
  }
  return requestJob(form, { key: parts, jobs, signal, multi: true })
}

function combineCandidates(results) {
  const hasOverlapScores = results.every(result =>
    result.candidates.every(candidate => Number.isFinite(candidate.similarity)))
  const byFont = new Map()
  for (const result of results) {
    for (const candidate of result.candidates) {
      const score = hasOverlapScores ? candidate.similarity : 1 / candidate.rank
      const existing = byFont.get(candidate.font_id)
      if (existing) {
        existing.matches += 1
        existing.score += score
        existing.distance += candidate.distance
      } else {
        byFont.set(candidate.font_id, { ...candidate, glyph: result.glyph, matches: 1, score })
      }
    }
  }
  const ranked = [...byFont.values()].map(candidate => ({
    ...candidate,
    comparedGlyphs: results.length,
    similarity: hasOverlapScores ? candidate.score / results.length : undefined,
    distance: candidate.distance / candidate.matches,
  }))
  ranked.sort((a, b) => {
    const order = hasOverlapScores
      ? b.similarity - a.similarity || a.distance - b.distance
      : b.matches - a.matches || b.score - a.score
    return order || a.font_id.localeCompare(b.font_id)
  })
  const families = new Set()
  return ranked.filter(candidate => {
    if (families.has(candidate.family)) return false
    families.add(candidate.family)
    return true
  }).slice(0, 3).map((candidate, index) => ({ ...candidate, rank: index + 1 }))
}

function shapeSimilarity({ similarity, distance }) {
  const score = similarity ?? 1 - Math.sqrt(Math.min(1, Math.max(0, distance)))
  return `${(score * 100).toFixed(1)}%`
}

async function searchParts(parts, combined = false, jobs = new Map()) {
  resetSearch()
  const controller = new AbortController()
  activeSearch = controller
  scanning.value = true
  announcement.value = '닮은 글꼴을 찾는 중이에요.'
  try {
    if (combined) {
      let batch
      try {
        batch = await requestMultipleFonts(parts, controller.signal, jobs)
      } catch (error) {
        if (![404, 413].includes(error.status)) throw error
      }
      if (batch) {
        if (activeSearch !== controller) return
        resultGlyph.value = batch.glyph
        candidates.value = batch.candidates.map(candidate => ({
          ...candidate, comparedGlyphs: batch.compared_glyphs,
        }))
        if (batch.compared_glyphs < parts.length) {
          ocrStatus.value = `비교할 수 있는 ${batch.compared_glyphs}글자로 검색했어요.`
        }
        announcement.value = '글꼴 후보 ' + candidates.value.length + '개를 찾았어요.'
        if (!candidates.value.length) failureReason.value = 'no_match'
        return
      }
    }
    const results = []
    let rejectedCrop
    for (const part of parts) {
      try {
        results.push(await requestFont(part, controller.signal, jobs))
      } catch (error) {
        if (!combined || error.status !== 422) throw error
        rejectedCrop = error
      }
    }
    if (activeSearch !== controller) return
    if (!results.length) throw rejectedCrop
    resultGlyph.value = results.map(result => result.glyph).join('')
    candidates.value = combined ? combineCandidates(results) : results[0].candidates
    if (rejectedCrop) ocrStatus.value = `비교할 수 있는 ${results.length}글자로 검색했어요.`
    announcement.value = '글꼴 후보 ' + candidates.value.length + '개를 찾았어요.'
    if (!candidates.value.length) failureReason.value = 'no_match'
  } catch (error) {
    if (activeSearch !== controller) return
    if (error.pollTimedOut) resumeSearch.value = () => searchParts(parts, combined, jobs)
    searchError.value = error instanceof TypeError
      ? '검색 서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.' : error.message
    if (error.status === 422) failureReason.value = 'unindexed'
    announcement.value = searchError.value
  } finally {
    if (activeSearch === controller) {
      activeSearch = null
      scanning.value = false
    }
  }
}

function openPicker() {
  imageInput.value.click()
}

function cancelRemoval() {
  removalAnimation?.cancel()
  removalAnimation = null
  dismissing.value = false
}

function resetSearch() {
  activeSearch?.abort()
  activeSearch = null
  resumeSearch.value = null
  scanning.value = false
  candidates.value = []
  searchError.value = ''
  failureReason.value = ''
  resultGlyph.value = ''
  resultRating.value = ''
  ratingStatus.value = ''
}

async function submitRating() {
  if (!showCandidates.value || !resultRating.value || sendingFeedback.value) return
  sendingFeedback.value = true
  ratingStatus.value = ''
  const form = new FormData()
  form.append('reason', resultRating.value)
  form.append('candidate_id', candidates.value[0].font_id)
  form.append('similarity', String(candidates.value[0].similarity))
  form.append('recognized_text', glyphInput.value || resultGlyph.value)
  if (resultRating.value === 'different') {
    form.append('suggested_family', suggestedFamily.value.trim())
    if (feedbackConsent.value) {
      form.append('consent', 'true')
      form.append('image', selection.value.file)
    }
  }
  try {
    const response = await requestSearch('/api/search/feedback', form)
    ratingStatus.value = response?.message?.startsWith('서체 수집 요청')
      ? response.message : '평가가 접수됐어요. 알려주셔서 감사합니다.'
  } catch (error) {
    ratingStatus.value = error instanceof TypeError
      ? '접수 서버에 연결할 수 없어요. 입력한 내용을 그대로 두었으니 잠시 후 다시 제출해 주세요.'
      : error.message || '평가를 제출하지 못했어요.'
  } finally {
    sendingFeedback.value = false
  }
}

async function submitFeedback() {
  if (!selection.value || !feedbackConsent.value || sendingFeedback.value) return
  sendingFeedback.value = true
  feedbackStatus.value = ''
  const form = new FormData()
  form.append('image', selection.value.file)
  form.append('consent', 'true')
  form.append('reason', failureReason.value || 'low_similarity')
  form.append('recognized_text', glyphInput.value || resultGlyph.value)
  form.append('suggested_family', suggestedFamily.value.trim())
  try {
    const response = await requestSearch('/api/search/feedback', form)
    feedbackStatus.value = response?.message || '개선 사례가 접수됐어요.'
  } catch (error) {
    feedbackStatus.value = error instanceof TypeError
      ? '접수 서버에 연결할 수 없어요. 입력한 내용을 그대로 두었으니 잠시 후 다시 제출해 주세요.'
      : error.message || '제출하지 못했어요. 잠시 후 다시 시도해 주세요.'
  } finally {
    sendingFeedback.value = false
  }
}

async function searchSelected() {
  if (!selection.value) return
  const glyphs = [...glyphInput.value.normalize('NFC').replace(/\s+/gu, '')]
  const revision = ++glyphRevision
  const file = selection.value.file
  const report = message => {
    ocrStatus.value = message
    announcement.value = message
  }
  if (glyphs.length > maxSearchGlyphs || glyphs.some(glyph => !/^[가-힣]$/u.test(glyph))) {
    report(`이미지 속 한글을 최대 ${maxSearchGlyphs}글자까지 입력해 주세요.`)
    return
  }
  ocrStatus.value = ''
  if (glyphs.length > 1) {
    const total = await glyphAnalysis
    if (revision !== glyphRevision || selection.value?.file !== file) return
    if (total !== glyphs.length || glyphRegions.length !== glyphs.length) {
      report(`이미지에서 구분한 글자가 ${total ?? 0}개예요. 입력한 ${glyphs.length}글자와 대응할 수 없어요.`)
      return
    }
    return void searchParts(glyphRegions.map((part, index) => ({ ...part, glyph: glyphs[index] })), true)
  }
  const [glyph] = glyphs
  const total = !glyph ? await glyphAnalysis : undefined
  if (revision !== glyphRevision || selection.value?.file !== file) return
  const indexed = glyphRegions.filter(part => part.indexed)
  if (!glyph && (total > 1 || selection.value.documentImage)) {
    if (indexed.length) return void searchParts(indexed, true)
    failureReason.value = 'unreadable'
    return report('이미지에서 비교할 글자를 읽지 못했어요.')
  }
  const region = glyphRegions.length > 1 && glyphRegions.find(part => part.glyph === glyph)
  void searchParts([region || { file, glyph }])
}

function setSelection(next) {
  cancelRemoval()
  resetSearch()
  if (selection.value) URL.revokeObjectURL(selection.value.src)
  selection.value = next
  glyphRegions = []
  longDocument.value = false
  glyphAnalysis = undefined
  glyphInput.value = ''
  ocrStatus.value = ''
  feedbackConsent.value = false
  suggestedFamily.value = ''
  feedbackStatus.value = ''
}

async function analyzeImage(image, file, request) {
  const revision = glyphRevision
  const isCurrent = () => request === selectionRequest && selection.value?.file === file
  const documentImage = isDocumentImage(image)
  ocrStatus.value = '이미지 속 글자를 읽고 있어요.'
  try {
    const { recognizeGlyphs } = await import('./ocr.js')
    const { parts, total } = await recognizeGlyphs(image)
    if (!isCurrent()) return
    glyphRegions = parts
    longDocument.value = total >= 40
    if (revision !== glyphRevision) return total
    if (total > 1 || documentImage) {
      const indexed = parts.filter(part => part.indexed)
      if (indexed.length) {
        const lines = new Set(indexed.map(part => part.lineNumber)).size
        ocrStatus.value = `인식한 ${total}글자 중 ${lines}줄의 ${indexed.length}글자를 비교해요.`
        void searchParts(indexed, true)
      } else {
        ocrStatus.value = '색인에 있는 글자를 읽지 못했어요. 이미지 속 글자를 직접 입력할 수 있어요.'
        failureReason.value = 'unreadable'
      }
    } else {
      ocrStatus.value = ''
      void searchParts([{ file }])
    }
    return total
  } catch {
    if (isCurrent() && revision === glyphRevision) {
      if (documentImage) {
        ocrStatus.value = '이미지에서 비교할 글자를 읽지 못했어요.'
        failureReason.value = 'unreadable'
      }
      else {
        ocrStatus.value = ''
        void searchParts([{ file }])
      }
    }
  }
}

function handleInput(event) {
  const file = event.target.files[0]
  event.target.value = ''
  if (file) selectFile(file)
}

async function selectFile(file, knownGlyph = '') {
  const request = ++selectionRequest
  cancelRemoval()
  error.value = ''

  if (!supportedTypes.has(file.type) && (file.type || !/\.(png|jpe?g|webp)$/i.test(file.name))) {
    error.value = 'JPG, PNG, WebP 이미지를 선택해 주세요.'
    return
  }

  if (file.size > maxSize) {
    error.value = '이미지는 10 MB 이하여야 해요.'
    return
  }

  const src = URL.createObjectURL(file)
  const image = new Image()
  image.src = src
  try {
    await image.decode()
  } catch {
    URL.revokeObjectURL(src)
    if (request === selectionRequest) error.value = '이미지를 열 수 없어요. 다른 파일을 선택해 주세요.'
    return
  }

  if (request !== selectionRequest) {
    URL.revokeObjectURL(src)
    return
  }

  const pickerWasFocused = document.activeElement === chooseButton.value
  setSelection({
    file,
    src,
    name: file.name,
    detail: `${image.naturalWidth} × ${image.naturalHeight} px`,
    aspectRatio: image.naturalWidth / image.naturalHeight,
    documentImage: isDocumentImage(image),
  })
  if (knownGlyph) {
    glyphInput.value = knownGlyph
    void searchParts([{ file, glyph: knownGlyph }])
  } else glyphAnalysis = analyzeImage(image, file, request)
  if (pickerWasFocused) {
    await nextTick()
    replaceButton.value?.focus()
  }
}

function handleDragEnter(event) {
  if (event.dataTransfer.types.includes('Files')) dragDepth.value += 1
}

function handleDragLeave() {
  dragDepth.value = Math.max(0, dragDepth.value - 1)
}

function handleDragOver(event) {
  if (event.dataTransfer.types.includes('Files')) event.dataTransfer.dropEffect = 'copy'
}

function handleDrop(event) {
  dragDepth.value = 0
  if (event.dataTransfer.files.length > 1) {
    selectionRequest += 1
    cancelRemoval()
    error.value = '한 번에 이미지 한 장씩 올려 주세요.'
    return
  }

  const file = event.dataTransfer.files[0]
  if (file) selectFile(file)
}

async function removeImage() {
  if (dismissing.value) return
  selectionRequest += 1
  error.value = ''

  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    dismissing.value = true
    const animation = previewImage.value.animate(
      [
        { transform: 'scale(1)', opacity: 1 },
        { transform: 'scale(.96, 1.03) rotate(-1deg)', opacity: 1, offset: .32 },
        { transform: 'translate(14px, -9px) scale(.55, .02)', opacity: 0 },
      ],
      { duration: 290, easing: 'cubic-bezier(.35, .05, .5, 1)', fill: 'forwards' },
    )
    removalAnimation = animation
    await animation.finished.catch(() => {})
    if (removalAnimation !== animation) return
  }

  setSelection(null)
  announcement.value = '선택한 이미지를 지웠어요.'
  await nextTick()
  chooseButton.value?.focus()
}

async function showSample() {
  const request = ++selectionRequest
  let blob
  try {
    const font = '600 96px "S-Core Dream"'
    const faces = await document.fonts.load(font, sampleGlyph)
    if (!faces.length) throw new Error('Sample font unavailable')
    const canvas = document.createElement('canvas')
    canvas.width = 960
    canvas.height = 540
    const context = canvas.getContext('2d')
    context.fillStyle = '#faf9f5'
    context.fillRect(0, 0, canvas.width, canvas.height)
    context.fillStyle = '#1e3f2b'
    context.font = font
    context.textAlign = 'center'
    context.textBaseline = 'middle'
    context.fillText(sampleGlyph, canvas.width / 2, canvas.height / 2)
    blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    if (!blob) throw new Error('Sample image could not be rendered')
  } catch {
    if (request === selectionRequest) error.value = '체험 이미지를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.'
    return
  }
  if (request !== selectionRequest) return

  const file = new File([blob], '에스코어드림-가.png', { type: 'image/png' })
  await selectFile(file, sampleGlyph)
  if (selection.value?.file !== file) return
  uploadTitle.value.focus({ preventScroll: true })
  workspace.value.scrollIntoView({ block: 'nearest' })
}

onBeforeUnmount(() => {
  selectionRequest += 1
  setSelection(null)
})
</script>

<template>
  <header class="site-header">
    <div class="container header-inner">
      <a class="wordmark" href="/" aria-label="gueljaro 홈">
        <svg aria-hidden="true" width="160" height="36" viewBox="0 0 175 40" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M27.5 11.5C28.7 9.7 31.3 9.7 32.5 11.5L41.2 24.8C42.5 26.8 41.1 29.5 38.7 29.5H21.3C18.9 29.5 17.5 26.8 18.8 24.8L27.5 11.5Z" fill="#8FA86B"/>
          <path d="M27.3 19.5H32.7M30 19.5L27.2 24.5M30 19.5L32.8 24.5" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M14.5 7.5C15.7 5.7 18.3 5.7 19.5 7.5L30.2 24.8C31.5 26.8 30.1 29.5 27.7 29.5H6.3C3.9 29.5 2.5 26.8 3.8 24.8L14.5 7.5Z" fill="#1E3F2B"/>
          <path d="M14.2 15.8H19.5V21.5" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
          <text x="48" y="27" fill="#1E3F2B" font-family="Pretendard, system-ui, sans-serif" font-size="25" font-weight="700" letter-spacing="-0.03em">gueljaro</text>
        </svg>
      </a>
      <button class="button button-quiet demo-button" type="button" @click="showSample">
        <span class="icon icon-scan" aria-hidden="true"></span>샘플로 체험하기
      </button>
    </div>
  </header>

  <main class="container">
    <section class="hero" aria-labelledby="hero-title">
      <div class="hero-copy">
        <h1 id="hero-title">이 글꼴, <span>뭐지?</span></h1>
        <p>사진이나 스크린샷 속 글꼴이 궁금할 때<br class="desktop-break"> 이미지를 올려 닮은 글꼴을 찾아보세요.</p>
      </div>

      <div class="hero-art" aria-hidden="true">
        <div class="specimen-stack"></div>
        <div class="specimen">
          <div class="specimen-target">
            <span class="specimen-type"><span>가</span><span>나</span><span>다</span></span>
            <span class="specimen-corners"></span>
            <span class="specimen-scan"></span>
          </div>
        </div>
        <div class="specimen-label">
          <span class="specimen-label-icon">가</span>
          <div><span>샘플 글꼴</span><strong>온글잎 콘콘체</strong></div>
        </div>
      </div>
    </section>

    <p v-if="failureReason && !scanning" class="mobile-result-status">
      <a href="#search-results">검색 결과 없음 · 글꼴 후보로 이동 ↓</a>
    </p>
    <div id="workspace" ref="workspace" class="workspace">
      <section class="panel upload-panel" aria-labelledby="upload-title">
        <h2 id="upload-title" ref="uploadTitle" tabindex="-1">이미지 업로드</h2>
        <input
          ref="imageInput"
          type="file"
          accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
          hidden
          @change="handleInput"
        >

        <div
          class="upload-area"
          :class="{ 'is-dragging': dragDepth > 0, 'has-preview': selection }"
          @dragenter.prevent="handleDragEnter"
          @dragleave="handleDragLeave"
          @dragover.prevent="handleDragOver"
          @drop.prevent="handleDrop"
        >
          <div v-if="!selection" class="drop-content">
            <span class="tile upload-tile" aria-hidden="true"><span class="icon icon-image"></span></span>
            <p>이미지를 여기에 끌어다 놓으세요</p>
            <button
              ref="chooseButton"
              class="button button-primary"
              type="button"
              aria-describedby="file-hint file-error"
              @click="openPicker"
            >파일 선택</button>
            <p id="file-hint" class="file-hint">한글 이미지 · JPG, PNG, WebP · 최대 10 MB</p>
          </div>

          <div v-else class="file-preview" :class="{ 'is-dismissing': dismissing }">
            <div class="preview-stage">
              <div ref="previewImage" class="preview-image" :style="{ '--image-ratio': selection.aspectRatio }">
                <img :src="selection.src" alt="선택한 이미지 미리보기">
                <span v-if="scanning" class="preview-scan" aria-hidden="true"></span>
              </div>
            </div>
            <div class="file-details">
              <div class="file-description">
                <p class="file-name" :title="selection.name">{{ selection.name }}</p>
                <p class="file-info">{{ selection.detail }}</p>
              </div>
              <div class="file-actions">
                <button ref="replaceButton" class="button button-quiet" type="button" aria-describedby="file-error" @click="openPicker">이미지 변경</button>
                <button class="button button-quiet remove-button" type="button" aria-label="이미지 삭제" :aria-disabled="dismissing" @click="removeImage">×</button>
              </div>
            </div>
          </div>
        </div>

        <form class="glyph-form" @submit.prevent="searchSelected">
          <label for="search-glyph">이미지 속 글자 (선택)</label>
          <input id="search-glyph" v-model="glyphInput" type="text"
                 autocomplete="off" spellcheck="false" aria-describedby="ocr-status"
                 @input="glyphRevision++; ocrStatus = ''">
          <button class="button button-primary" type="submit" :disabled="!selection || dismissing">
            글꼴 검색
          </button>
        </form>
        <p id="ocr-status" class="file-hint" aria-live="polite">{{ ocrStatus }}</p>

        <p id="file-error" class="file-error" role="alert">{{ error }}</p>
      </section>

      <section id="search-results" class="panel results-panel" :class="{ 'has-no-results': failureReason && !scanning }" aria-labelledby="results-title" :aria-busy="scanning">
        <div class="panel-heading">
          <h2 id="results-title">글꼴 후보</h2>
        </div>

        <div v-if="scanning" class="result-status search-loading">
          <img class="search-mascot" :src="searchMascot" alt="">
          <p class="status-title">검색중입니다.</p>
          <div class="search-dots" aria-hidden="true">
            <span v-for="dot in 10" :key="dot" :style="{ '--dot-order': dot }"></span>
          </div>
        </div>

        <div v-else-if="failureReason || (!selection && !searchError)" class="empty-result-box">
          <h3 class="empty-title">{{ selection ? '검색 결과 없음' : '어떤 글꼴인지 찾아볼까요?' }}</h3>
          <img v-if="failureReason" class="empty-mascot" :src="emptyMascot" alt="">
          <p v-if="selection" class="empty-desc">
            {{ failureReason === 'unindexed' ? searchError : '글자가 너무 흐리거나 겹쳐 있으면 인식이 어려워요.' }}<br>
            <strong>글자 1~3개만 또렷하게 잘라서</strong> 다시 올려주시겠어요?
          </p>
          <p v-else class="empty-desc">한글이 담긴 이미지를 올리면 바로 검색해요.</p>
          <button type="button" class="button button-primary" @click="openPicker">{{ selection ? '다른 이미지로 다시 찾기' : '이미지 선택' }}</button>
        </div>

        <div v-else-if="!showCandidates" class="result-status">
          <span class="result-icon" aria-hidden="true"><span class="icon icon-scan"></span><span>가</span></span>
          <p class="status-title">{{ resultStatus[0] }}</p>
          <p class="status-text">{{ resultStatus[1] }}</p>
          <button v-if="resumeSearch" type="button" class="button button-quiet" @click="resumeSearch">
            검색 상태 다시 확인
          </button>
        </div>

        <ol v-else class="candidate-list" aria-label="검색한 글꼴 후보">
          <li v-for="(candidate, index) in candidates" :key="candidate.font_id" class="candidate" :style="{ '--row': index }">
            <div>
              <p>{{ candidate.family }}</p>
              <span>{{ candidate.style }} · 모양 유사도 {{ shapeSimilarity(candidate) }}<template v-if="candidate.comparedGlyphs"> · {{ candidate.compared_glyphs ?? candidate.matches }}글자 비교</template></span>
            </div>
            <a class="candidate-source" :href="candidate.source_url" target="_blank" rel="noopener noreferrer"
               :aria-label="candidate.family + ' 공식 배포처'">배포처 ↗</a>
            <img v-if="candidateText" :key="candidateText" class="candidate-text-preview"
                 :src="`/api/search/preview/${candidate.font_id}?text=${encodeURIComponent(candidateText)}&lines=${longDocument ? 2 : 1}`"
                 :alt="`${candidate.family} 서체로 쓴 ${candidateText}`"
                 @error="$event.target.hidden = true">
          </li>
        </ol>
        <form v-if="showCandidates" class="feedback-form" @submit.prevent="submitRating">
          <div class="rating-question">
            <h3>이 결과가 찾던 서체인가요?</h3>
            <p>1위 · {{ candidates[0].family }} · 모양 유사도 {{ shapeSimilarity(candidates[0]) }}<template v-if="candidates[0].comparedGlyphs"> · {{ candidates[0].compared_glyphs ?? candidates[0].matches }}글자 비교</template></p>
          </div>
          <fieldset class="rating-options">
            <legend class="screen-reader-only">검색 결과 평가</legend>
            <label><input v-model="resultRating" type="radio" value="matched" name="result-rating"> 일치해요</label>
            <label><input v-model="resultRating" type="radio" value="similar" name="result-rating"> 비슷해요</label>
            <label><input v-model="resultRating" type="radio" value="different" name="result-rating"> 완전히 달라요</label>
          </fieldset>
          <template v-if="resultRating === 'different'">
            <label for="rating-family">수집을 요청할 서체명 (선택)</label>
            <input id="rating-family" v-model="suggestedFamily" maxlength="120" type="text">
            <label class="feedback-consent"><input v-model="feedbackConsent" type="checkbox"> 검색 개선을 위해 올린 이미지와 분석 결과를 저장하는 데 동의합니다.</label>
          </template>
          <button class="button button-primary" type="submit" :disabled="!resultRating || sendingFeedback || ratingStatus.includes('접수됐어요')">{{ sendingFeedback ? '제출 중…' : resultRating === 'different' && suggestedFamily.trim() ? '서체 수집 요청 제출' : '평가 제출' }}</button>
          <p role="status" aria-live="polite">{{ ratingStatus }}</p>
        </form>
        <p v-if="weakMatch" class="file-hint">닮은 서체를 확실하게 찾지 못했어요. 이미지 상태나 보유한 서체 범위 때문일 수 있어요.</p>
        <form v-if="showFeedback && !showCandidates" class="feedback-form" @submit.prevent="submitFeedback">
          <h3>검색 개선에 도움을 주세요</h3>
          <p>찾으시는 서체를 확인하지 못했어요. 보내주신 사례를 검토해 검색을 개선하겠습니다.</p>
          <label for="suggested-family">수집을 요청할 서체명 (선택)</label>
          <input id="suggested-family" v-model="suggestedFamily" maxlength="120" type="text">
          <label class="feedback-consent"><input v-model="feedbackConsent" type="checkbox"> 검색 개선을 위해 업로드한 이미지와 분석 정보를 저장하는 데 동의합니다.</label>
          <button class="button button-primary" type="submit" :disabled="!feedbackConsent || sendingFeedback || feedbackStatus.includes('접수됐어요')">{{ sendingFeedback ? '제출 중…' : suggestedFamily.trim() ? '서체 수집 요청 제출' : '개선 사례 제출' }}</button>
          <p role="status" aria-live="polite">{{ feedbackStatus }}</p>
        </form>
      </section>

      <p class="screen-reader-only" role="status">{{ announcement }}</p>
    </div>
  </main>
</template>
