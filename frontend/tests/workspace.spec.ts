import { expect, test, type Page } from '@playwright/test'
import { AxeBuilder } from '@axe-core/playwright'

const lecture = {
  id: 'v0', title: 'Signals and systems', source_type: 'upload', status: 'ready', rag_status: 'indexed',
  duration: 2356, language: 'en', created_at: '2026-08-14T10:00:00Z',
}
const library = [
  lecture,
  { ...lecture, id: 'v1', title: 'Neural networks from scratch', language: 'hi', duration: 3048, created_at: '2026-08-13T10:00:00Z' },
  { ...lecture, id: 'v2', title: 'Introduction to probability', duration: 1990, created_at: '2026-08-12T10:00:00Z',
    status: 'processing', rag_status: 'pending', stage: 'transcribing', progress: 38 },
]
const segments = [
  { start: 0, end: 8, text: 'A signal is a function of time.' },
  { start: 8, end: 17, text: 'A sine wave repeats after each period.' },
]
const slides = [1, 2].map((id) => ({
  id, slide_index: id, included: true, timestamp_seconds: 8 * (id - 1),
  timestamp_formatted: id === 1 ? '0:00' : '0:08', ocr_text: 'Signal amplitude',
}))

async function mockSession(page: Page, signedIn = true) {
  if (signedIn) await page.addInitScript(() => localStorage.setItem('videomind_token', 'test-only'))
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.slice(4)
    const responses: Record<string, unknown> = {
      '/health': { llm_provider: 'excerpts' },
      '/auth/me': { email: 'student@example.org' },
      '/account/usage': { used_bytes: 780 * 1024 ** 2, limit_bytes: 2 * 1024 ** 3, active_jobs: 1, job_limit: 3, unmeasured_files: 0 },
      '/videos': library,
      '/videos/v0': lecture,
      '/videos/v0/media-ticket': { token: 'mock', expires: 2524608000 },
      '/videos/v0/transcript': { segments },
      '/videos/v0/chapters': [],
      '/videos/v0/translations': [],
      '/videos/v0/chat-history': [],
      '/videos/v0/slides/status': { status: 'completed', current_stage: 'completed', progress: 100 },
      '/videos/v0/slides': { slides },
      '/videos/v0/study': { content: [{ front: 'What is a signal?', back: 'A function of time.' }] },
    }
    if (path.includes('/slides/1/') || path.includes('/slides/2/'))
      return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="210"><rect width="400" height="210" fill="teal"/></svg>' })
    if (path === '/auth/register') return route.fulfill({ status: 409, json: { detail: 'Email already in use.' } })
    if (path === '/auth/login') return route.fulfill({ json: { access_token: 'test-only' } })
    if (!(path in responses)) return route.fulfill({ status: 404, json: { detail: 'Not available' } })
    await route.fulfill({ json: responses[path] })
  })
  await page.goto('/')
}

async function expectFits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
}

test('no serious automated WCAG findings across account, library, transcript and board preview', async ({ page }) => {
  test.setTimeout(60000)
  const check = async (view: string) => {
    const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze()
    const blockers = violations.filter((v) => v.impact === 'critical' || v.impact === 'serious')
      .map((v) => ({ rule: v.id, nodes: v.nodes.slice(0, 4).map((n) => [n.target, n.failureSummary]) }))
    expect.soft(blockers, view).toEqual([])
  }
  await mockSession(page, false)
  await check('registration')
  await page.evaluate(() => localStorage.setItem('videomind_token', 'test-only'))
  await page.reload()
  await page.getByRole('button', { name: 'Open Signals and systems' }).waitFor()
  await check('library')
  await page.getByRole('button', { name: 'Light mode' }).click()
  await check('light library')
  await page.getByRole('button', { name: 'Open Signals and systems' }).click()
  await page.getByLabel('Transcript at 0:08').waitFor()
  await check('light transcript')
  await page.getByRole('button', { name: 'Dark mode' }).click()
  await check('transcript')
  await page.getByRole('button', { name: 'Boards & slides' }).click()
  await check('boards')
  await page.getByRole('button', { name: /Preview slide 01 0:00/i }).click()
  await check('board preview')
  await page.keyboard.press('Escape')
  for (const name of ['AI Lecture Notes', 'Translate', 'Summary', 'Ask video', 'Chapters', 'Subtitles', 'Export', 'Study assistant']) {
    await page.getByRole('group', { name: 'Lecture tools' }).getByRole('button', { name }).click()
    await check(name)
  }
})

test('sign-in form, visible errors, and server-sourced usage', async ({ page }) => {
  await mockSession(page, false)
  await page.getByLabel('Email address').fill('student@example.org')
  await page.getByLabel('Password').fill('test-only-password')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email already in use.')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByLabel('Email address').clear()
  await page.getByLabel('Password').clear()
  if (process.env.SAVE_PREVIEWS) {
    await page.mouse.move(0, 0)
    await page.getByLabel('Password').blur()
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: '../docs/sign-in-preview.png' })
  }
  await page.getByLabel('Email address').fill('student@example.org')
  await page.getByLabel('Password').fill('test-only-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('meter')).toHaveAttribute('value', String(780 * 1024 ** 2))
  await expect(page.getByRole('article')).toHaveCount(3)
  if (process.env.SAVE_PREVIEWS) {
    await page.mouse.move(0, 0)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: '../docs/library-preview.png' })
  }
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByLabel('Email address')).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(0)
})

test('filter library, search captions, preview boards and return focus', async ({ page }) => {
  await mockSession(page)
  await page.getByLabel('Filter videos by status').selectOption('working')
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByRole('progressbar')).toHaveAttribute('value', '38')
  await page.getByLabel('Filter videos by status').selectOption('ready')
  await page.getByPlaceholder('Search your library').fill('signals')
  await expect(page.getByRole('article')).toHaveCount(1)
  const opener = page.getByRole('button', { name: 'Open Signals and systems' })
  await opener.click()
  await expect(page.getByRole('main')).toBeFocused()
  await page.getByLabel('Find in transcript').fill('sine')
  await expect(page.getByLabel('Transcript at 0:08')).toBeVisible()
  await expect(page.getByLabel('Transcript at 0:00')).toHaveCount(0)
  await page.getByRole('button', { name: 'Boards & slides' }).click()
  const preview = page.getByRole('button', { name: /Preview slide 01 0:00/i })
  await preview.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('Close preview')).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(dialog).toContainText('Slide 2 of 2')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(preview).toBeFocused()
  await page.getByRole('button', { name: 'Back to library' }).click()
  await expect(opener).toBeFocused()
  await expect(page.getByRole('article')).toHaveCount(1)
})

test('file transfer awaits server acceptance and retrying status is not ready', async ({ page }) => {
  await mockSession(page)
  // An intercepted route never sends bytes. Supply browser progress events while
  // the simulated server holds the response, including an indeterminate start.
  await page.evaluate(() => {
    const send = XMLHttpRequest.prototype.send
    XMLHttpRequest.prototype.send = function (body) {
      if (body instanceof FormData) {
        window.addEventListener('fixture:upload', (event) => {
          const loaded = (event as CustomEvent<number>).detail
          this.upload.dispatchEvent(new ProgressEvent('progress', { loaded, total: 8192, lengthComputable: true }))
        })
      }
      send.call(this, body)
    }
  })
  let release!: () => void
  const waitForAcceptance = new Promise<void>((resolve) => { release = resolve })
  const queued = { ...lecture, status: 'processing', stage: 'retrying', progress: 0, rag_status: 'pending' }
  await page.route('**/api/videos/v0', (route) => route.fulfill({ json: queued }))
  await page.route('**/api/videos/upload', async (route) => {
    await waitForAcceptance
    await route.fulfill({ json: queued })
  })
  await page.locator('input[type="file"]').setInputFiles({
    name: 'fixture.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(8192),
  })
  try {
    await expect(page.getByRole('progressbar', { name: 'Video upload' })).not.toHaveAttribute('value')
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('fixture:upload', { detail: 2048 })))
    await expect(page.getByText('Uploading · 25%')).toBeVisible()
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('fixture:upload', { detail: 8192 })))
    await expect(page.getByText('Transfer complete. Checking file…')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Choose video file' })).toBeDisabled()
  } finally { release() }
  await expect(page.getByText('retrying · 0%')).toBeVisible()
  await expect(page.getByRole('progressbar', { name: 'Transcription progress' })).toHaveAttribute('value', '0')
  await expect(page.getByLabel('Transcript at 0:08')).toHaveCount(0)
  await page.route('**/api/videos/v0', (route) => route.fulfill({ json: lecture }))
  await expect(page.getByLabel('Transcript at 0:08')).toBeVisible({ timeout: 7000 })
})

test('signed TUS transfer recovers at the accepted offset without exposing login credentials', async ({ page }) => {
  const origin = 'https://storage.example.invalid'
  const endpoint = origin + '/storage/v1/upload/resumable'
  const chunk = 6 * 1024 ** 2
  const size = chunk + 1024
  let patches = 0
  let resumed = false
  await mockSession(page)
  await page.route('**/api/account/usage', (route) => route.fulfill({ json: {
    used_bytes: 0, limit_bytes: size * 2, resumable_max_bytes: size, active_jobs: 0, job_limit: 3,
  } }))
  await page.route('**/api/uploads', (route) => route.fulfill({ json: {
    url: origin + '/object?token=temporary', bucket: 'private', object: 'user/video/source.mp4',
    resumable_url: endpoint, chunk_bytes: chunk, upload_id: 'reservation',
  } }))
  await page.route(endpoint + '**', (route) => {
    const req = route.request()
    const headers = {
      'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*',
      'Access-Control-Allow-Methods': 'POST, PATCH, HEAD, OPTIONS', 'Access-Control-Expose-Headers': '*',
      'Tus-Resumable': '1.0.0', 'Upload-Offset': String(chunk), 'Upload-Length': String(size),
    }
    if (req.method() === 'OPTIONS') return route.fulfill({ headers, status: 204 })
    expect(req.headers().authorization).toBeUndefined()
    expect(req.headers()['x-signature']).toBe('temporary')
    if (req.method() === 'POST')
      return route.fulfill({ status: 201, headers: { ...headers, Location: endpoint + '/session' } })
    if (req.method() === 'HEAD') {
      resumed = true
      return route.fulfill({ status: 200, headers })
    }
    expect(req.headers()['upload-offset']).toBe(String(chunk))
    if (++patches === 1) return route.fulfill({ status: 503, headers })
    return route.fulfill({ status: 204, headers: { ...headers, 'Upload-Offset': String(size) } })
  })
  await page.route('**/api/uploads/reservation/complete', (route) => route.fulfill({ json: lecture }))
  await page.reload()
  await expect(page.getByRole('meter')).toHaveAttribute('max', String(2 * size))
  await page.locator('input[type=file]').setInputFiles({ name: 'lecture.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(size) })
  await expect(page.getByLabel('Find in transcript')).toBeVisible({ timeout: 12000 })
  expect(resumed).toBe(true)
  expect(patches).toBe(2)
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('temporary')
})

test('study JSON and Quick Notes PDF wait for owner-scoped tasks', async ({ page }) => {
  await mockSession(page)
  await page.getByRole('button', { name: 'Open Signals and systems' }).click()
  await page.getByLabel('Transcript at 0:08').waitFor()
  const tools = page.getByRole('group', { name: 'Lecture tools' })
  await tools.getByRole('button', { name: 'Study assistant' }).click()
  for (const [path, task] of [['study', 'cards'], ['notes/quick.pdf', 'guide']]) {
    await page.route('**/api/videos/v0/' + path, async (route) => {
      expect(route.request().headers().prefer).toBe('respond-async')
      await route.fulfill({ status: 202, json: { task_id: task, status: 'pending' } })
    })
    let polls = 0
    await page.route('**/api/tasks/' + task, async (route) => {
      expect(route.request().headers().authorization).toBe('Bearer test-only')
      if (!polls++) return route.fulfill({ status: 202, json: { task_id: task, status: 'running' } })
      if (task === 'guide') return route.fulfill({ contentType: 'application/pdf', body: '%PDF-1.4' })
      return route.fulfill({ json: { content: [{ front: 'Which signal?', back: 'A sine wave.' }] } })
    })
  }
  await page.getByLabel('Material type').selectOption('flashcards')
  await page.getByRole('button', { name: 'Generate material' }).click()
  await expect(page.getByText('Which signal?')).toBeVisible()
  await tools.getByRole('button', { name: 'Export' }).click()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Quick notes PDF' }).first().click()
  expect((await download).suggestedFilename()).toMatch(/-quick-notes\.pdf$/)
})

test('edit a section, keep its timestamp and send the current revision', async ({ page }) => {
  await mockSession(page)
  const section = { title: 'Waves', start: 8, explanation: 'A signal varies.', mode: 'excerpts',
    examples: [], observations: [], formulas: [], definitions: [] }
  const notes = { revision: 'a'.repeat(64), sections: [section],
    final: { summary: 'Review signals.', takeaways: [], revision: [], definitions: [], quiz: [] } }
  await page.route('**/api/videos/v0/notes*', async (route) => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().headers().prefer).toBe('respond-async')
      expect(route.request().postDataJSON()).toEqual({
        revision: notes.revision, section: 0, title: 'Period', language: 'original', explanation: 'A sine wave repeats.',
      })
      return route.fulfill({ json: { ...notes, sections: [{ ...section, mode: 'edited', title: 'Period', explanation: 'A sine wave repeats.' }] } })
    }
    return route.fulfill({ json: notes })
  })
  await page.getByRole('button', { name: 'Open Signals and systems' }).click()
  await page.getByRole('button', { name: 'AI Lecture Notes', exact: true }).click()
  await page.getByRole('button', { name: 'Edit section' }).click()
  await page.getByLabel('Section heading').fill('Period')
  await page.getByLabel('Your explanation').fill('A sine wave repeats.')
  await page.setViewportSize({ width: 375, height: 812 })
  await expectFits(page)
  await page.getByRole('button', { name: 'Save section' }).click()
  await expect(page.getByText('Personal notes')).toBeVisible()
  await expect(page.getByRole('link', { name: /0:08.*Period/ })).toBeVisible()
  await expectFits(page)
})

test('chapter selection scopes search and carries into chat', async ({ page }) => {
  await mockSession(page)
  await page.route('**/api/videos/v0/chapters', (route) => route.fulfill({
    json: [{ title: 'Signals', start: 0, end: 8 }, { title: 'Frequency', start: 8, end: 17 }],
  }))
  await page.route('**/api/videos/v0/search', (route) => {
    expect(route.request().postDataJSON().chapter).toBe(2)
    return route.fulfill({ json: { results: [{ source: 'speech', start: 8, text: 'A sine wave repeats.' }] } })
  })
  await page.getByRole('button', { name: 'Open Signals and systems' }).click()
  const scope = page.getByLabel('Search and chat scope')
  await scope.selectOption('2')
  await page.getByLabel('Search by meaning').fill('Frequency')
  await page.getByRole('button', { name: 'Semantic search' }).click()
  await expect(page.getByText('1 relevant moment')).toBeVisible()
  await page.getByRole('button', { name: 'Ask video', exact: true }).click()
  await expect(scope).toHaveValue('2')
  await page.setViewportSize({ width: 375, height: 812 })
  await expectFits(page)
})

test('light theme, mobile tools and flashcard reveal', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await mockSession(page)
  await page.getByRole('button', { name: 'Light mode' }).click()
  await expect(page.getByRole('button', { name: 'Dark mode' })).toBeVisible()
  await expectFits(page)
  if (process.env.SAVE_PREVIEWS) await page.screenshot({ path: test.info().outputPath('mobile-library.png') })
  await page.getByRole('button', { name: 'Open Signals and systems' }).click()
  await page.getByLabel('Find in transcript').waitFor()
  await expectFits(page)
  if (process.env.SAVE_PREVIEWS) await page.screenshot({ path: test.info().outputPath('mobile-workspace.png'), fullPage: true })
  for (const name of ['Boards & slides', 'AI Lecture Notes', 'Translate', 'Summary', 'Ask video', 'Chapters', 'Subtitles', 'Export', 'Study assistant']) {
    await page.getByRole('group', { name: 'Lecture tools' }).getByRole('button', { name }).click()
    await expectFits(page)
  }
  await page.getByLabel('Material type').selectOption('flashcards')
  await page.getByRole('button', { name: 'Generate material' }).click()
  await page.getByText('Reveal answer and explanation').click()
  await expect(page.getByText('A function of time.', { exact: true })).toBeVisible()
})
