<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef } from 'vue'

const maxSize = 10 * 1024 * 1024
const supportedTypes = new Set(['image/png', 'image/jpeg', 'image/webp'])
const candidates = [
  { name: '바탕', font: 'batang', accuracy: 98 },
  { name: '나눔명조', font: 'nanum', accuracy: 87 },
  { name: 'Noto Serif KR', font: 'noto', accuracy: 73 },
]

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
let scanTimer
let removalAnimation

const showCandidates = computed(() => selection.value?.kind === 'sample' && !scanning.value)
const resultStatus = computed(() => {
  if (scanning.value) return ['샘플 이미지 확인 중', '글자 영역을 살펴보고 있어요.']
  if (selection.value) return ['이미지가 준비됐어요', '글꼴 분석은 백엔드 연결 후 사용할 수 있어요.']
  return ['아직 표시할 후보가 없어요', '샘플로 글꼴 후보 화면을 체험해 보세요.']
})

function openPicker() {
  imageInput.value.click()
}

function cancelRemoval() {
  removalAnimation?.cancel()
  removalAnimation = null
  dismissing.value = false
}

function setSelection(next) {
  cancelRemoval()
  window.clearTimeout(scanTimer)
  scanning.value = false
  if (selection.value?.kind === 'upload') URL.revokeObjectURL(selection.value.src)
  selection.value = next
}

function handleInput(event) {
  const file = event.target.files[0]
  event.target.value = ''
  if (file) selectFile(file)
}

async function selectFile(file) {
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
    kind: 'upload',
    src,
    name: file.name,
    detail: `${image.naturalWidth} × ${image.naturalHeight} px`,
    aspectRatio: image.naturalWidth / image.naturalHeight,
  })
  announcement.value = resultStatus.value.join('. ')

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

function createSampleImage() {
  const canvas = document.createElement('canvas')
  canvas.width = 960
  canvas.height = 540
  const context = canvas.getContext('2d')
  const background = context.createLinearGradient(0, 0, canvas.width, canvas.height)
  background.addColorStop(0, '#f0f0dd')
  background.addColorStop(1, '#e0e9ca')
  context.fillStyle = background
  context.fillRect(0, 0, canvas.width, canvas.height)

  context.fillStyle = '#24281d'
  context.font = '170px "Batang", "AppleMyungjo", "Noto Serif CJK KR", serif'
  context.textAlign = 'center'
  context.textBaseline = 'middle'
  context.fillText('가나다', canvas.width / 2, canvas.height / 2)
  return canvas.toDataURL('image/png')
}

function showSample() {
  selectionRequest += 1
  error.value = ''
  setSelection({
    kind: 'sample',
    src: createSampleImage(),
    name: '가나다.png',
    detail: '샘플 이미지 · 960 × 540 px',
    aspectRatio: 16 / 9,
  })

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (reducedMotion) {
    announcement.value = '샘플 글꼴 후보 3개가 표시됐어요.'
  } else {
    scanning.value = true
    announcement.value = resultStatus.value[0]
    scanTimer = window.setTimeout(() => {
      scanning.value = false
      announcement.value = '샘플 글꼴 후보 3개가 표시됐어요.'
    }, 850)
  }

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
      <a class="wordmark" href="#top" aria-label="글자로 홈">
        <span class="brand-mark" aria-hidden="true">
          <span class="brand-glyph">가</span>
          <span class="brand-street">로</span>
        </span>
        <span class="wordmark-name">글자로</span>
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
        <p>사진이나 스크린샷 속 글꼴이 궁금할 때.<br class="desktop-break"> 이미지를 올려 닮은 글꼴을 찾아보세요.</p>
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
          <div><span>샘플 글꼴</span><strong>바탕</strong></div>
        </div>
      </div>
    </section>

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
            <p id="file-hint" class="file-hint">JPG, PNG, WebP · 최대 10 MB</p>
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

        <p id="file-error" class="file-error" role="alert">{{ error }}</p>
      </section>

      <section class="panel results-panel" aria-labelledby="results-title" :aria-busy="scanning">
        <div class="panel-heading">
          <h2 id="results-title">글꼴 후보</h2>
          <span v-if="showCandidates" class="demo-tag">예시 결과</span>
        </div>

        <div v-if="!showCandidates" class="result-status" :class="{ 'is-scanning': scanning }">
          <span class="result-icon" aria-hidden="true"><span class="icon icon-scan"></span><span>가</span></span>
          <p class="status-title">{{ resultStatus[0] }}</p>
          <p class="status-text">{{ resultStatus[1] }}</p>
        </div>

        <ol v-else class="candidate-list" aria-label="샘플 글꼴 후보">
          <li v-for="(candidate, index) in candidates" :key="candidate.name" class="candidate" :style="{ '--row': index }">
            <span class="candidate-letter" :class="`candidate-${candidate.font}`" aria-hidden="true">가</span>
            <div><p>{{ candidate.name }}</p><span>명조</span></div>
            <div class="candidate-score"><span>정확도</span><strong>{{ candidate.accuracy }}%</strong></div>
          </li>
        </ol>
      </section>

      <p class="screen-reader-only" role="status">{{ announcement }}</p>
    </div>
  </main>
</template>
