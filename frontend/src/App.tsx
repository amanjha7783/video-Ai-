import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowDownToLine,
  ArrowLeft,
  BookOpen,
  BrainCircuit,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Clock3,
  Download,
  ExternalLink,
  FileText,
  Film,
  Languages,
  Layers,
  Library,
  ListVideo,
  LoaderCircle,
  LogOut,
  Maximize2,
  MessageSquareText,
  Moon,
  Play,
  Plus,
  Presentation,
  RefreshCw,
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Subtitles,
  Sun,
  Trash2,
  Video,
  WandSparkles,
  X,
} from 'lucide-react'
import {
  api,
  prepareMedia,
  clearMedia,
  downloadExport,
  downloadSlidePdf,
  downloadSlideZip,
  mediaUrl,
  slideImageUrl,
  slideThumbnailUrl,
} from './lib/api'

import { GenerationProgress, useBatches } from './GenerationProgress'
import { LectureNotes } from './LectureNotes'
import { Dashboard, Quota, formatTime, isProcessing, stageLabel, type VideoItem, type Usage } from './Library'
import { Brand, Signal } from './StudioArt'
import { QuickNotesButton } from './QuickNotesButton'
import { useJobPolling } from './useJobPolling'

type Segment = {
  text: string; start: number; end: number; speaker?: string | null
  confidence?: number | null
  words?: { word: string; start: number }[] | null
}
type ChatItem = {
  role: 'user' | 'assistant'
  content: string
  sources?: {
    start: number
    end: number
    text: string
    score?: number
    seek?: number
    slide_id?: number
    board_time?: number
    source?: string
  }[]
}
type SlideItem = {
  id: number
  available?: boolean
  slide_index: number
  timestamp_seconds: number
  timestamp_formatted: string
  included: boolean
  ocr_text?: string
  section_start?: number
  width?: number
  height?: number
  created_at?: string
}
type SlideJob = {
  id?: string
  status: string
  progress: number
  current_stage: string
  total_frames_processed: number
  total_slides_detected: number
  error_message?: string
  created_at?: string
  completed_at?: string
}

const languages = [
  ['hi', 'Hindi'],
  ['hinglish', 'Hinglish'],
  ['en', 'English'],
  ['mr', 'Marathi'],
  ['bn', 'Bengali'],
  ['gu', 'Gujarati'],
  ['ta', 'Tamil'],
  ['te', 'Telugu'],
  ['kn', 'Kannada'],
  ['ml', 'Malayalam'],
  ['pa', 'Punjabi'],
  ['ur', 'Urdu'],
  ['es', 'Spanish'],
  ['fr', 'French'],
  ['de', 'German'],
  ['zh', 'Chinese'],
  ['ja', 'Japanese'],
  ['ar', 'Arabic'],
  ['pt', 'Portuguese'],
]
const tabs = [
  { id: 'transcript', label: 'Transcript', icon: FileText },
  { id: 'slides', label: 'Boards & slides', icon: Presentation },
  { id: 'notes', label: 'AI Lecture Notes', icon: BookOpen },
  { id: 'translate', label: 'Translate', icon: Languages },
  { id: 'summary', label: 'Summary', icon: Sparkles },
  { id: 'chat', label: 'Ask video', icon: MessageSquareText },
  { id: 'study', label: 'Study assistant', icon: BookOpen },
  { id: 'chapters', label: 'Chapters', icon: ListVideo },
  { id: 'subtitles', label: 'Subtitles', icon: Subtitles },
  { id: 'export', label: 'Export', icon: ArrowDownToLine },
]

function errorMessage(error: any) {
  const detail = error?.response?.data?.detail
  if (Array.isArray(detail)) return detail.map((item) => item.msg).join(' · ')
  return (typeof detail === 'string' && detail) || error?.message || 'Something went wrong. Please try again.'
}

export default function App() {
  const [token, setToken] = useState(localStorage.getItem('videomind_token') || '')
  const login = async (email: string, password: string, mode: 'login' | 'register') => {
    const response = await api.post('/auth/' + mode, { email, password })
    localStorage.setItem('videomind_token', response.data.access_token)
    setToken(response.data.access_token)
  }
  const logout = useCallback(() => {
    clearMedia()
    localStorage.removeItem('videomind_token')
    setToken('')
  }, [])
  return token ? <Session key={token} logout={logout} /> : <AuthScreen onAuth={login} />
}

function Session({ logout }: { logout: () => void }) {
  const [userEmail, setUserEmail] = useState('')
  const [dark, setDark] = useState(localStorage.getItem('theme') !== 'light')
  const [llm, setLlm] = useState<string | null>(null)
  useEffect(() => {
    const check = () =>
      api
        .get('/health')
        .then((res) => setLlm(res.data.llm_provider ?? (res.data.llm_configured ? 'remote' : 'excerpts')))
        .catch(() => setLlm('offline'))
    void check()
    const timer = window.setInterval(check, 30000)
    return () => window.clearInterval(timer)
  }, [])
  useEffect(() => {
    localStorage.setItem('theme', dark ? 'dark' : 'light')
  }, [dark])
  const [videos, setVideos] = useState<VideoItem[]>([])
  const [selected, setSelected] = useState<VideoItem | null>(null)
  const [loading, setLoading] = useState(false)
  const [fetching, setFetching] = useState(true)
  const [filter, setFilter] = useState({ search: '', status: '' })
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [syncError, setSyncError] = useState(false)
  const [workerOffline, setWorkerOffline] = useState(false)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [upload, setUpload] = useState<{ loaded: number; total?: number } | null>(null)
  const request = useRef<AbortController | null>(null)
  const libraryRequest = useRef(0)
  const main = useRef<HTMLElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    const checkWorker = () => {
      void api.get('/ready', { signal: controller.signal })
        .then(({ data }) => setWorkerOffline(data.worker_online === false))
        .catch(() => { /* A failed API request doesn't establish worker state. */ })
    }
    checkWorker()
    const timer = window.setInterval(checkWorker, 30000)
    return () => {
      controller.abort()
      window.clearInterval(timer)
    }
  }, [])

  const exportAccount = async () => {
    try {
      const { data } = await api.get('/account/export', { responseType: 'blob' })
      const url = URL.createObjectURL(data)
      const link = document.createElement('a')
      link.href = url
      link.download = 'videomind-account.ndjson'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  const openVideo = (video: VideoItem | null, target?: string) => {
    setSelected(video)
    requestAnimationFrame(() => {
      const destination = (target && document.getElementById(target)) || main.current
      destination?.focus()
      if (destination === main.current) window.scrollTo(0, 0)
    })
  }

  const refreshVideos = useCallback(async () => {
    const ticket = ++libraryRequest.current
    const current = () => ticket === libraryRequest.current
    void api.get('/account/usage')
      .then(({ data }) => { if (current()) setUsage(data) })
      .catch(() => { if (current()) setUsage(null) })
    try {
      const response = await api.get<VideoItem[]>('/videos')
      if (!current()) return
      setVideos(response.data)
      setSyncError(false)
      setSelected((old) => old && (response.data.find((v) => v.id === old.id) || null))
    } catch (e) {
      if (current()) setSyncError(true)
      throw e
    } finally {
      if (current()) setFetching(false)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    api.get('/auth/me', { signal: controller.signal })
      .then((res) => setUserEmail(res.data.email))
      .catch((e) => {
        if (controller.signal.aborted) return
        if (e.response?.status === 401) logout()
        else setError('Could not load your profile. Check your connection and reload.')
      })
    void refreshVideos().catch(() => undefined)
    return () => {
      controller.abort()
      request.current?.abort()
      libraryRequest.current++
    }
  }, [logout, refreshVideos])

  const watching = syncError || (!selected && (videos.some(isProcessing) || Boolean(usage?.active_jobs)))
  useEffect(() => {
    if (!watching) return
    let stopped = false
    let timer: number
    const schedule = () => {
      if (!stopped) timer = window.setTimeout(() => {
        void refreshVideos().catch(() => undefined).finally(schedule)
      }, 5000)
    }
    schedule()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [watching, refreshVideos])

  const addVideo = async (file?: File, url?: string) => {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    setUpload(file ? { loaded: 0 } : null)
    setError('')
    setNotice('')
    try {
      const options = { signal: controller.signal }
      let response
      if (file && import.meta.env.VITE_STORAGE_ORIGIN && file.size > 6 * 1024 ** 2 &&
          file.size <= (usage?.resumable_max_bytes ?? 0)) {
        const { resumableUpload } = await import('./lib/resumable')
        response = await resumableUpload(file, controller.signal, (loaded) => {
          if (request.current === controller) setUpload({ loaded, total: file.size })
        })
      } else if (file) {
        const body = new FormData()
        body.append('file', file)
        response = await api.post('/videos/upload', body, {
          ...options,
          onUploadProgress: ({ loaded, total }) => {
            if (request.current === controller) setUpload({ loaded, total })
          },
        })
      } else {
        response = await api.post('/videos/process-url', { url }, options)
      }
      setNotice(file ? 'Upload accepted.' : 'Link accepted.')
      openVideo(response.data)
      await refreshVideos().catch(() => undefined)
    } catch (e) {
      if (!controller.signal.aborted) setError(errorMessage(e))
    } finally {
      request.current = null
      setLoading(false)
      setUpload(null)
    }
  }
  const removeVideo = async (video: VideoItem) => {
    if (!window.confirm(`Delete “${video.title}” and its processed data?`)) return
    try {
      await api.delete(`/videos/${video.id}`)
      if (selected?.id === video.id) setSelected(null)
      await refreshVideos()
      setNotice('Video deleted.')
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <div className={dark ? 'app dark' : 'app light'}>
      <a className="skip-link" href="#main-content">Skip to main content</a>
      <aside className="sidebar" aria-label="Workspace navigation">
        <Brand />
        <div className="side-label">WORKSPACE</div>
        <button className={`side-link ${!selected ? 'active' : ''}`} aria-current={!selected ? "page" : undefined} onClick={() => openVideo(null)}>
          <Library size={17} /> My library
        </button>
        <button className="side-link" onClick={() => openVideo(null, 'choose-video')}>
          <Plus size={17} /> New video
        </button>
        <div className="side-label side-spacer">
          RECENT VIDEOS
        </div>
        <div className="side-video-list">
          {videos.slice(0, 7).map((video) => (
            <button
              className={`side-video ${selected?.id === video.id ? 'selected' : ''}`}
              key={video.id}
              onClick={() => openVideo(video)}
              aria-current={selected?.id === video.id ? 'page' : undefined}
            >
              <Film size={15} />
              <span>{video.title}</span>
            </button>
          ))}
          {!videos.length && <p className="side-empty">Your processed videos will appear here.</p>}
        </div>
        <div className="sidebar-bottom">
          <Quota usage={usage} />
          <div className="user-mini">
            <div className="avatar">{userEmail.slice(0, 1).toUpperCase() || 'U'}</div>
            <div className="user-copy">
              <b>{userEmail || 'Your account'}</b>
              <span>Personal workspace</span>
            </div>
          </div>
          <button className="side-link" onClick={() => setDark(!dark)}>
            {dark ? <Sun size={17} /> : <Moon size={17} />} {dark ? 'Light mode' : 'Dark mode'}
          </button>
          <button className="side-link" onClick={exportAccount} title="Export my data">
            <Download size={17} /> Export my data
          </button>
          <button className="side-link" onClick={logout}>
            <LogOut size={17} /> Sign out
          </button>
        </div>
      </aside>

      <main id="main-content" className="main-area" ref={main} tabIndex={-1}>
        <header className="topbar">
          <div className="breadcrumb">
            <span>Workspace</span>
            <ChevronRight size={14} />
            <b>{selected ? 'Video workspace' : 'My library'}</b>
          </div>
          <div className="topbar-right">
            <span className={llm && llm !== 'offline' ? 'status-dot' : 'status-dot offline'} />{' '}
            <span>
              {llm === null
                ? 'Checking service'
                : llm === 'offline' ? 'Service unavailable' : llm === 'local'
                  ? 'Local AI · Qwen'
                  : llm === 'remote'
                    ? 'Model configured'
                    : 'Source excerpts mode'}
            </span>
            <div className="top-avatar">{userEmail.slice(0, 1).toUpperCase()}</div>
          </div>
        </header>
        {notice && (
          <div className="toast success" role="status">
            <Check size={16} />
            {notice}
            <button aria-label="Dismiss confirmation" onClick={() => setNotice('')}>
              <X size={14} />
            </button>
          </div>
        )}
        {error && (
          <div role="alert" className="toast danger">
            <CircleHelp size={16} />
            {error}
            <button aria-label="Dismiss error" onClick={() => setError('')}>
              <X size={14} />
            </button>
          </div>
        )}
        {syncError && <p className="sync-error" role="alert">Library updates unavailable. Retrying…</p>}
        {workerOffline && (
          <p className="sync-error" role="status">Processing is offline. Queued work will wait for a worker. Saved lectures remain available.</p>
        )}
        {loading && (
          <div className="upload-status" role="status">
            {upload ? (
              <>
                {upload.total && upload.loaded >= upload.total ? 'Transfer complete. Checking file…'
                  : upload.total ? 'Uploading · ' + Math.floor(upload.loaded / upload.total * 100) + '%' : 'Uploading video…'}
                <progress aria-label="Video upload" value={upload.total ? upload.loaded : undefined} max={upload.total} />
              </>
            ) : 'Checking link…'}
          </div>
        )}
        {selected ? (
          <VideoWorkspace
            llm={llm}
            key={selected.id}
            video={selected}
            onBack={() => {
              openVideo(null, 'open-' + selected.id)
              void refreshVideos().catch(() => undefined)
            }}
            onUpdated={refreshVideos}
            onError={setError}
          />
        ) : (
          <Dashboard videos={videos} loading={loading} fetching={fetching} usage={usage} filter={filter} onFilter={setFilter}
            onAdd={addVideo} onOpen={openVideo} onDelete={removeVideo} />
        )}
        <footer className="footer">
          <span>VideoMind AI</span>
          <span>Lecture workspace</span>
        </footer>
      </main>
    </div>
  )
}

function AuthScreen({
  onAuth,
}: {
  onAuth: (email: string, password: string, mode: 'login' | 'register') => Promise<void>
}) {
  const [mode, setMode] = useState<'login' | 'register'>('register')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await onAuth(email, password, mode)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="auth-page">
      <div className="auth-visual">
        <Brand />
        <div className="auth-copy">
          <div className="eyebrow">LECTURE WORKSPACE</div>
          <h1>
            From classroom
            <br />
            <em>to study guide.</em>
          </h1>
          <p>Find the exact moment a teacher wrote an equation, then review it alongside the explanation.</p>
        </div>
        <Signal />
        <div className="auth-foot"><Languages size={17} /> Multilingual transcripts <span /> <Presentation size={17} /> Original boards</div>
      </div>
      <div className="auth-panel">
        <form className="auth-form" onSubmit={submit}>
          <div className="eyebrow">VIDEOMIND AI</div>
          <h2>{mode === 'register' ? 'Create your workspace' : 'Welcome back'}</h2>
          <p className="muted">
            {mode === 'register' ? 'Start turning video into knowledge.' : 'Sign in to continue to your video library.'}
          </p>
          <label>
            Email address
            <input
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="At least 8 characters"
              minLength={8}
              required
            />
          </label>
          {error && <div className="inline-error" role="alert">{error}</div>}
          <button className="primary-btn full" disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={17} /> : null}
            {mode === 'register' ? 'Create account' : 'Sign in'} <ChevronRight size={17} />
          </button>
          <p className="auth-switch">
            {mode === 'register' ? 'Already have an account?' : 'New to VideoMind?'}{' '}
            <button type="button" disabled={busy} onClick={() => {
              setMode(mode === 'register' ? 'login' : 'register')
              setError('')
            }}>
              {mode === 'register' ? 'Sign in' : 'Create account'}
            </button>
          </p>
          <div className="auth-note">Your videos and transcripts are private to your account.</div>
        </form>
      </div>
    </div>
  )
}

function VideoWorkspace({
  llm,
  video,
  onBack,
  onUpdated,
  onError,
}: {
  video: VideoItem
  onBack: () => void
  llm: string | null
  onUpdated: () => Promise<void>
  onError: (message: string) => void
}) {
  const [mediaReady, setMediaReady] = useState(false)
  const [mediaFailed, setMediaFailed] = useState(false)
  const openMedia = useCallback(async () => {
    setMediaFailed(false)
    try {
      await prepareMedia(video.id)
      setMediaReady(true)
    } catch {
      setMediaFailed(true)
    }
  }, [video.id])
  useEffect(() => { void openMedia() }, [openMedia])
  const [activeTab, setActiveTab] = useState('transcript')
  const [currentVideo, setCurrentVideo] = useState(video)
  const [segments, setSegments] = useState<Segment[]>([])
  const [revision, setRevision] = useState<string>()
  const [chapterScope, setChapterScope] = useState('')
  const [translation, setTranslation] = useState<Segment[]>([])
  const [targetLanguage, setTargetLanguage] = useState(video.language === 'hi' ? 'en' : 'hi')
  const translationBatches = useBatches()
  const [chapterLanguage, setChapterLanguage] = useState('original')
  const [selectedLanguage, setSelectedLanguage] = useState('original')
  const [summaryKind, setSummaryKind] = useState('detailed')
  const [summaryLanguage, setSummaryLanguage] = useState('original')
  const [summary, setSummary] = useState('')
  const [question, setQuestion] = useState('')
  const [chatLanguage, setChatLanguage] = useState('auto')
  const [youtubeStart, setYoutubeStart] = useState(0)
  const [chat, setChat] = useState<ChatItem[]>([])
  const [notesLanguage, setNotesLanguage] = useState('original')
  const [studyLanguage, setStudyLanguage] = useState('original')
  const [translatedSearch, setTranslatedSearch] = useState('')
  const [studyKind, setStudyKind] = useState('notes')
  const [studyResult, setStudyResult] = useState<any>(null)
  const [difficulty, setDifficulty] = useState('medium')
  const [count, setCount] = useState(10)
  const [chapters, setChapters] = useState<any[]>([])
  const [search, setSearch] = useState('')
  const [semanticQuery, setSemanticQuery] = useState('')
  const [searched, setSearched] = useState(false)
  const [saved, setSaved] = useState(false)
  const [searchResults, setSearchResults] = useState<any[]>([])
  const [busy, setBusy] = useState(false)
  const [saveBusy, setSaveBusy] = useState(false)
  const [subFormat, setSubFormat] = useState('srt')
  const [exportKind, setExportKind] = useState('transcript')
  const [exportFormat, setExportFormat] = useState('pdf')
  const [activeTime, setActiveTime] = useState(0)
  const [translationLanguages, setTranslationLanguages] = useState<string[]>([])
  const [slides, setSlides] = useState<SlideItem[]>([])
  const [missingSlides, setMissingSlides] = useState(0)
  const [slideJob, setSlideJob] = useState<SlideJob | null>(null)
  const [slideBusy, setSlideBusy] = useState(false)
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [slideFps, setSlideFps] = useState(1.0)
  const [slideSensitivity, setSlideSensitivity] = useState(0.02)
  const [slideWidth, setSlideWidth] = useState(1280)
  const [slideMinInterval, setSlideMinInterval] = useState(1.5)
  const [slideDedupe, setSlideDedupe] = useState(true)
  const videoRef = useRef<HTMLVideoElement>(null)
  const [frozenStart, setFrozenStart] = useState<number | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const previewOpen = lightboxIndex !== null && Boolean(slides[lightboxIndex])
  useEffect(() => {
    if (previewOpen) dialog.current?.showModal()
  }, [previewOpen])

  const readBoards = useCallback(async (signal: AbortSignal) => {
    const { data } = await api.get<SlideJob>(`/videos/${video.id}/slides/status`, { signal })
    setSlideJob(data)
    if (data.status === 'processing' || data.status === 'pending') return true
    const list = await api.get(`/videos/${video.id}/slides`, { signal })
    const gallery: SlideItem[] = list.data.slides || []
    const available = gallery.filter((slide) => slide.available !== false)
    setSlides(available)
    setMissingSlides(gallery.length - available.length)
    return false
  }, [video.id])
  const boards = useJobPolling(readBoards)

  const readLecture = useCallback(async (signal: AbortSignal) => {
    const { data } = await api.get<VideoItem>(`/videos/${video.id}`, { signal })
    setCurrentVideo(data)
    if (isProcessing(data)) return true
    const [transcript, translations, chapterList, history] = await Promise.all([
      api.get(`/videos/${video.id}/transcript`, { signal }),
      api.get(`/videos/${video.id}/translations`, { signal }),
      api.get(`/videos/${video.id}/chapters`, { signal }),
      api.get(`/videos/${video.id}/chat-history`, { signal }),
    ])
    setSegments(transcript.data.segments || [])
    setRevision(transcript.data.revision)
    setTranslationLanguages(
      translations.data.filter((item: { stale?: boolean }) => !item.stale).map((item: { language: string }) => item.language),
    )
    setChapters(chapterList.data || [])
    setChat(history.data || [])
    return false
  }, [video.id])
  const lecture = useJobPolling(readLecture)
  const working = isProcessing(currentVideo)
  const extracting = slideJob?.status === 'processing' || slideJob?.status === 'pending'
  const wasWorking = useRef(working || extracting)
  useEffect(() => {
    if (wasWorking.current && !working && !extracting) void onUpdated().catch(() => undefined)
    wasWorking.current = working || extracting
  }, [working, extracting, onUpdated])

  const triggerSlideExtract = async () => {
    setSlideBusy(true)
    try {
      const res = await api.post(`/videos/${video.id}/slides/extract`, {
        sample_fps: slideFps,
        output_width: slideWidth,
        detection_threshold: slideSensitivity,
        min_interval_seconds: slideMinInterval,
        duplicate_removal: slideDedupe,
      })
      setSlideJob(res.data)
      boards.restart()
      setActiveTab('slides')
    } catch (e) {
      onError(errorMessage(e))
    } finally {
      setSlideBusy(false)
    }
  }

  const toggleBoard = (slide: SlideItem) =>
    runAction(async () => {
      setSlides((old) => old.map((s) => (s.id === slide.id ? { ...s, included: !s.included } : s)))
      try {
        await api.patch('/videos/' + video.id + '/slides/' + slide.id, { included: !slide.included })
      } catch (error) {
        boards.restart()
        throw error
      }
    })

  const handleDeleteSlides = async () => {
    if (!window.confirm('Delete all extracted slides and the PDF export for this video?')) return
    try {
      await api.delete(`/videos/${video.id}/slides`)
      setSlides([])
      setMissingSlides(0)
      setSlideJob({
        status: 'not_started',
        progress: 0,
        current_stage: 'idle',
        total_frames_processed: 0,
        total_slides_detected: 0,
      })
    } catch (e) {
      onError(errorMessage(e))
    }
  }

  const runAction = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      onError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const seek = (time: number) => {
    if (youtubeId) setYoutubeStart(Math.floor(time))
    if (videoRef.current) {
      videoRef.current.currentTime = time
      videoRef.current.play().catch(() => undefined)
    }
    setActiveTime(time)
  }
  const translate = () =>
    runAction(async () => {
      const language = languages.find(([code]) => code === targetLanguage)?.[1] || targetLanguage
      const result = await translationBatches.generate('/videos/' + video.id + '/translate', {
        language: targetLanguage,
        language_name: language,
      })
      if (!result) return
      setTranslatedSearch('')
      setTranslation(result.segments)
      setSelectedLanguage(targetLanguage)
      if (!translationLanguages.includes(targetLanguage)) setTranslationLanguages((old) => [...old, targetLanguage])
      await onUpdated()
    })
  const loadTranslation = async (code: string) => {
    if (code === 'original') {
      setSelectedLanguage(code)
      setTranslation([])
      return
    }
    await runAction(async () => {
      const response = await api.get(`/videos/${video.id}/translations/${code}`)
      setTranslation(response.data.segments || [])
      setSelectedLanguage(code)
    })
  }
  const createSummary = () =>
    runAction(async () => {
      const response = await api.post(`/videos/${video.id}/summarize`, { kind: summaryKind, language: summaryLanguage })
      setSummary(response.data.content)
      setActiveTab('summary')
    })
  const sendQuestion = () =>
    runAction(async () => {
      if (!question.trim()) return
      const text = question.trim()
      setQuestion('')
      setChat((old) => [...old, { role: 'user', content: text }])
      try {
        const response = await api.post(`/videos/${video.id}/chat`, {
          question: text,
          language: chatLanguage,
          chapter: Number(chapterScope) || undefined,
          top_k: 5,
        })
        setChat((old) => [...old, { role: 'assistant', content: response.data.answer, sources: response.data.sources }])
      } catch (e) {
        setChat((old) => [...old, { role: 'assistant', content: `Unable to answer: ${errorMessage(e)}` }])
        throw e
      }
    })
  const createStudy = () =>
    runAction(async () => {
      const response = await api.post(`/videos/${video.id}/study`, {
        kind: studyKind,
        language: studyLanguage,
        difficulty,
        count,
      })
      setStudyResult({ content: response.data.content, sources: response.data.sources || [] })
      setActiveTab('study')
    })
  const createChapters = () =>
    runAction(async () => {
      const response = await api.post('/videos/' + video.id + '/chapters', null, {
        params: { language: chapterLanguage },
      })
      setChapters(response.data.chapters || [])
      setChapterScope('')
      setSearchResults([])
      setSearched(false)
      setActiveTab('chapters')
    })
  const searchTranscript = () =>
    runAction(async () => {
      const response = await api.post(`/videos/${video.id}/search`, {
        query: semanticQuery, top_k: 10, chapter: Number(chapterScope) || undefined,
      })
      setSearched(true)
      setSearchResults(response.data.results || [])
    })
  const saveTranscript = () =>
    runAction(async () => {
      setSaveBusy(true)
      const normalized = segments.map(({ text, start, end, speaker }) => ({ text, start, end, speaker }))
      try {
        await api.put('/videos/' + video.id + '/transcript', { segments: normalized, revision })
        lecture.restart()
        setSaved(true)
        setSearchResults([])
        setSearched(false)
        setSelectedLanguage('original')
        setTranslation([])
      } finally {
        setSaveBusy(false)
      }
    })
  const downloadSubtitle = async () => {
    const response = await api.get(`/videos/${video.id}/subtitles/${selectedLanguage}`, {
      params: { fmt: subFormat },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(response.data)
    const a = document.createElement('a')
    a.href = url
    a.download = `videomind-${selectedLanguage}.${subFormat}`
    a.click()
    URL.revokeObjectURL(url)
  }
  const filteredSegments = segments.filter(
    (segment) => !search || segment.text.toLowerCase().includes(search.toLowerCase()),
  )
  const isReady = currentVideo.status === 'ready'
  const youtubeId =
    currentVideo.source_type === 'youtube' && currentVideo.source_url
      ? (() => {
          try {
            const u = new URL(currentVideo.source_url!)
            return u.hostname === 'youtu.be'
              ? u.pathname.slice(1)
              : u.searchParams.get('v') || u.pathname.split('/').filter(Boolean).pop()
          } catch {
            return ''
          }
        })()
      : ''
  const displayedSegments = selectedLanguage === 'original' ? segments : translation.length ? translation : segments

  const activeIndex = displayedSegments.findIndex((s) => activeTime >= s.start && activeTime < s.end)
  const upcoming = displayedSegments.findIndex((s) => s.start > activeTime)
  const nearest = activeIndex >= 0 ? activeIndex : upcoming < 0 ? displayedSegments.length - 1 : upcoming
  const peekStart = frozenStart ?? Math.max(0, nearest - 2)
  const included = slides.filter((s) => s.included).length
  const scopePicker = chapters.length > 0 && (
    <select className="scope-picker" aria-label="Search and chat scope" value={chapterScope} disabled={busy}
      onChange={(e) => {
        setChapterScope(e.target.value)
        setSearched(false)
        setSearchResults([])
      }}>
      <option value="">Entire lecture</option>
      {chapters.map((ch, i) => <option key={i} value={i + 1}>{i + 1}. {ch.title}</option>)}
    </select>
  )
  const messagesRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const box = messagesRef.current
    if (box) box.scrollTop = box.scrollHeight
  }, [chat, activeTab, busy])

  if (!mediaReady)
    return (
      <div className="page-content">
        <button className="back-link" onClick={onBack}>
          Back to library
        </button>
        {mediaFailed ? <div role="alert">Could not open the media. <button className="secondary-btn" onClick={openMedia}>Retry</button></div>
          : <p role="status">Opening lecture…</p>}
      </div>
    )
  return (
    <div className="page-content workspace-page">
      <button className="back-link" onClick={onBack}>
        <ArrowLeft size={16} /> Back to library
      </button>
      <div className="workspace-heading">
        <div>
          <div className="eyebrow">VIDEO WORKSPACE / {currentVideo.source_type.toUpperCase()}</div>
          <h1>
            {currentVideo.title}
          </h1>
          <div className="workspace-meta">
            <span>
              <Languages size={13} /> {currentVideo.language || 'Detecting language'}
            </span>
            <span>
              <Clock3 size={13} /> {currentVideo.duration ? formatTime(currentVideo.duration) : 'Duration pending'}
            </span>
            <span className={`rag-label ${currentVideo.rag_status === 'indexed' ? 'ok' : ''}`}>
              <span /> {currentVideo.rag_status === 'indexed' ? 'RAG indexed' : currentVideo.rag_status}
            </span>
          </div>
        </div>
        <div role="status" className={`status-chip ${isReady ? 'ready' : working ? 'working' : 'failed'}`}>
          {isReady ? <Check size={13} /> : working ? <LoaderCircle className="spin" size={13} /> : <CircleHelp size={13} />}
          {currentVideo.status}
        </div>
      </div>
      {(lecture.stale || boards.stale) && (
        <p role="alert" className="sync-error">
          {lecture.stale && boards.stale ? 'Lecture and board' : lecture.stale ? 'Lecture' : 'Board'} updates unavailable. Retrying…
        </p>
      )}
      {!isReady && (
        <div className="processing-banner" role="status">
          {working ? <LoaderCircle className="spin" size={18} /> : <CircleHelp size={18} />}
          <div>
            <b>{stageLabel(currentVideo)}{working && currentVideo.progress != null ? ' · ' + Math.floor(currentVideo.progress) + '%' : ''}</b>
            {working && <progress aria-label="Transcription progress" max={100} value={currentVideo.progress} />}
            <span>{currentVideo.error_message || (working ? 'Processing continues in the background. You can return to your library.' : 'Processing stopped.')}</span>
          </div>
        </div>
      )}
      {isReady && currentVideo.rag_status !== 'indexed' && (
        <div className="warning-banner" role="status">
          <CircleHelp size={17} />
          <span>
            {currentVideo.error_message || 'Transcript unavailable. Review the board gallery for visual material.'}
          </span>
        </div>
      )}
      {!segments.length && (currentVideo.status === 'failed' || (isReady && currentVideo.error_message)) && (
        <button
          className="secondary-btn"
          disabled={busy}
          onClick={() =>
            runAction(async () => {
              const res = await api.post('/videos/' + video.id + '/retry')
              setCurrentVideo(res.data)
              lecture.restart()
            })
          }
        >
          Retry transcription
        </button>
      )}
      <div className="player-transcript-grid">
        <div className="player-card">
          {youtubeId ? (
            <div className="youtube-frame">
              <iframe
                src={`https://www.youtube-nocookie.com/embed/${youtubeId}?start=${youtubeStart}`}
                title="Video player"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                allowFullScreen
              />
            </div>
          ) : working && currentVideo.source_type !== 'upload' ? (
            <div className="player-placeholder"><Video size={36} /> Preparing the video preview…</div>
          ) : ['upload', 'direct', 'generic_extractor'].includes(currentVideo.source_type) ? (
            <video
              ref={videoRef}
              className="video-player"
              aria-label={currentVideo.title}
              preload="metadata"
              src={mediaUrl(video.id)}
              controls
              onTimeUpdate={(e) => setActiveTime(e.currentTarget.currentTime)}
            />
          ) : (
            <div className="player-placeholder">
              <Video size={36} />
              <span>Video preview unavailable</span>
            </div>
          )}
          <div className="player-details">
            <div>
              <b>{currentVideo.title}</b>
              <small>{currentVideo.source_type === 'upload' ? 'Uploaded video' : 'Public video source'}</small>
            </div>
            <span className="duration-tag">{formatTime(currentVideo.duration || 0)}</span>
          </div>
        </div>
        <div className="transcript-peek">
          <div className="panel-header">
            <div>
              <div className="eyebrow">LIVE TRANSCRIPT</div>
              <h3>
                {selectedLanguage === 'original'
                  ? 'Original transcript'
                  : `${languages.find(([c]) => c === selectedLanguage)?.[1] || selectedLanguage} transcript`}
              </h3>
            </div>
            <span className="segment-count">{displayedSegments.length} segments</span>
          </div>
          <div className="peek-segments"
            onFocus={() => setFrozenStart(peekStart)}
            onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setFrozenStart(null) }}>
            {displayedSegments.slice(peekStart, peekStart + 7).map((segment, index) => (
              <button
                key={peekStart + index}
                aria-current={activeTime >= segment.start && activeTime < segment.end ? 'time' : undefined}
                className={`peek-segment ${activeTime >= segment.start && activeTime < segment.end ? 'active' : ''}`}
                onClick={() => seek(segment.start)}
              >
                <span>{formatTime(segment.start)}</span>
                <p>{segment.text}</p>
              </button>
            ))}
            {displayedSegments.length > 7 && (
              <button className="view-all" onClick={() => {
                setActiveTab('transcript')
                requestAnimationFrame(() => document.getElementById('transcript-search')?.focus())
              }}>
                View complete transcript <ChevronRight size={14} />
              </button>
            )}
            {!displayedSegments.length && (
              <p className="muted small-pad">Transcript will appear here after processing.</p>
            )}
          </div>
        </div>
      </div>
      <div className="workspace-tabs" role="group" aria-label="Lecture tools">
        {tabs.map((tab) => {
          const Icon = tab.icon
          return (
            <button key={tab.id} aria-pressed={activeTab === tab.id} aria-controls="workspace-panel"
              className={activeTab === tab.id ? 'active' : ''} onClick={() => setActiveTab(tab.id)}>
              <Icon size={15} /> {tab.label}
            </button>
          )
        })}
      </div>
      <section className="workspace-panel" id="workspace-panel" aria-label={tabs.find((t) => t.id === activeTab)?.label}>
        {activeTab === 'transcript' && (
          <div className="tool-layout">
            <div className="tool-main">
              <div className="panel-header">
                <div>
                  <div className="eyebrow">SOURCE TEXT</div>
                  <h2>Transcript editor</h2>
                </div>
                <button
                  className="secondary-btn"
                  onClick={saveTranscript}
                  disabled={!isReady || busy || saveBusy || !segments.length}
                >
                  {saveBusy || busy ? <LoaderCircle className="spin" size={15} /> : <Check size={15} />} Save & re-index
                </button>
              </div>
              <div className="transcript-toolbar">
                <div className="search-box">
                  <Search size={15} />
                  <input
                    id="transcript-search"
                    aria-label="Find in transcript"
                    type="search"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Find a word or phrase"
                  />
                </div>
                <span>
                  {segments.reduce((sum, item) => sum + item.text.split(/\s+/).filter(Boolean).length, 0)} words
                </span>
              </div>
              <div role="status" className="transcript-status">
                {saved && 'Transcript saved. '}{search && `${filteredSegments.length} matching segments`}
              </div>
              <div className="segment-list">
                {filteredSegments.map((segment, index) => (
                  <div className={`editable-segment ${segment.start <= activeTime && segment.end > activeTime ? 'active' : ''}`} key={`${segment.start}-${index}`}>
                    <button className="timestamp-button" onClick={() => seek(segment.start)}>
                      {formatTime(segment.start)}
                      <span>↗</span>
                    </button>
                    <textarea
                      aria-label={'Transcript at ' + formatTime(segment.start)}
                      value={segment.text}
                      disabled={!isReady || saveBusy}
                      onChange={(e) => {
                        setSaved(false)
                        setSegments((old) =>
                          old.map((item) => (item === segment
                            ? { ...item, text: e.target.value, confidence: null, words: null } : item)),
                        )
                      }}
                      rows={Math.max(1, Math.min(4, Math.ceil(segment.text.length / 100)))}
                    />
                    {(segment.speaker || segment.confidence != null) && (
                      <small className="speech-quality">
                        {segment.speaker && <span>{segment.speaker}</span>}
                        {segment.confidence != null && <span>Speech model score {segment.confidence.toFixed(2)} / 1</span>}
                      </small>
                    )}
                    {!!segment.words?.length && (
                      <details className="word-timings">
                        <summary>Jump to a word</summary>
                        {segment.words.map((word, i) => (
                          <button key={i} type="button" title={formatTime(word.start)} onClick={() => seek(word.start)}>
                            {word.word}
                          </button>
                        ))}
                      </details>
                    )}
                  </div>
                ))}
                {!filteredSegments.length && (
                  <div className="empty-state compact">
                    <p>No transcript segments yet, or no search matches.</p>
                  </div>
                )}
              </div>
            </div>
            <aside className="tool-aside">
              <div className="aside-card">
                <div className="icon-tile purple">
                  <BrainCircuit size={18} />
                </div>
                <h3>Lecture search</h3>
                <p>
                  {currentVideo.rag_status === 'indexed'
                    ? 'Find a concept across speech and readable boards. Select a result to play that moment.'
                    : 'Search the available transcript and board text by keyword.'}
                </p>
                <div className="aside-stat">
                  <span>Index status</span>
                  <b>{currentVideo.rag_status}</b>
                </div>
                <div className="aside-stat">
                  <span>Source language</span>
                  <b>{currentVideo.language || 'Unknown'}</b>
                </div>
              </div>
              <div className="aside-card">
                <h3>Search by meaning</h3>
                <p>Try a natural-language query to locate concepts even when the exact words are different.</p>
                <div className="stacked-input">
                  {scopePicker}
                  <input
                    aria-label="Search by meaning"
                    value={semanticQuery}
                    onChange={(e) => {
                      setSemanticQuery(e.target.value)
                      setSearched(false)
                      setSearchResults([])
                    }}
                    placeholder="e.g. explain gradient descent"
                  />
                  <button className="primary-btn full" onClick={searchTranscript} disabled={busy || !semanticQuery.trim()}>
                    <Search size={15} /> Semantic search
                  </button>
                </div>
                <div role="status" className="transcript-status">
                  {searched && `${searchResults.length} relevant moment${searchResults.length === 1 ? '' : 's'}`}
                </div>
                {searchResults.map((r, i) => (
                  <button className="search-result" key={i} onClick={() => seek(r.seek ?? r.start)}>
                    <span>
                      {formatTime(r.seek ?? r.start)} ·{' '}
                      {r.source === 'board' ? 'Board text' : r.source === 'image' ? 'Board' : 'Speech'}
                    </span>
                    <p>{r.text}</p>
                  </button>
                ))}
              </div>
            </aside>
          </div>
        )}
        {activeTab === 'notes' && (
          <LectureNotes
            videoId={video.id}
            title={currentVideo.title}
            canExtract={
              !slides.length && !slideBusy && slideJob?.status !== 'processing' && slideJob?.status !== 'pending'
            }
            extractSlides={triggerSlideExtract}
            hasSpeech={segments.length > 0}
            llm={llm}
            languages={languages}
            included={included}
            onSeek={seek}
            openBoards={() => setActiveTab('slides')}
            time={formatTime}
            language={notesLanguage}
            changeLanguage={setNotesLanguage}
          />
        )}
        {activeTab === 'slides' && (
          <div className="slides-view">
            <span role="status" className="sr-only">
              {slideJob?.status === 'completed' ? `Extraction complete, ${slides.length} boards available` : ''}
            </span>
            {slideJob?.status === 'cancelled' && <p role="status">Board extraction cancelled.</p>}
            {missingSlides > 0 && (
              <p className="note-hint" role="status">
                {missingSlides} saved slide images are missing. Extract slides again to rebuild the gallery. Quick notes
                can still use the transcript.
              </p>
            )}
            <div className="slides-header-bar">
              <div>
                <div className="eyebrow">AI SLIDE EXTRACTOR</div>
                <h2>Boards &amp; slides</h2>
                <div className="slides-stats">
                  <span>
                    <Presentation size={13} /> {included} of {slides.length} selected
                  </span>
                  <span>
                    <Clock3 size={13} /> Duration: {formatTime(currentVideo.duration || 0)}
                  </span>
                  {slideJob?.status === 'completed' && (
                    <span>
                      <Check size={13} color="#52d6a0" /> Extraction Ready
                    </span>
                  )}
                </div>
                {slides.length > 1 && (
                  <p className="note-hint">The PDF skips repeated slides. The ZIP keeps every screenshot.</p>
                )}
              </div>
              <div className="slide-action-btns">
                {slides.length > 0 && (
                  <>
                    <button
                      className="primary-btn"
                      disabled={busy || !included}
                      onClick={() => runAction(() => downloadSlidePdf(video.id, currentVideo.title))}
                    >
                      <Download size={14} /> Board-only PDF
                    </button>
                    <button
                      className="secondary-btn"
                      onClick={() => runAction(() => downloadSlideZip(video.id, currentVideo.title))}
                    >
                      <Layers size={14} /> All images · ZIP
                    </button>
                    <button className="secondary-btn" aria-expanded={showSettings} onClick={() => setShowSettings(!showSettings)}>
                      <SlidersHorizontal size={14} /> Settings
                    </button>
                    <button
                      className="secondary-btn danger-hover"
                      onClick={handleDeleteSlides}
                      title="Delete extracted slides"
                    >
                      <Trash2 size={14} />
                    </button>
                  </>
                )}
                {slides.length === 0 && (
                  <button
                    className="primary-btn"
                    onClick={triggerSlideExtract}
                    disabled={slideBusy || slideJob?.status === 'processing' || slideJob?.status === 'pending'}
                  >
                    {slideBusy || slideJob?.status === 'processing' ? (
                      <LoaderCircle className="spin" size={15} />
                    ) : (
                      <Sparkles size={15} />
                    )}
                    Extract Slides
                  </button>
                )}
              </div>
            </div>

            {showSettings && (
              <div className="slide-settings-box">
                <div className="eyebrow">EXTRACTION SETTINGS</div>
                <div className="settings-grid">
                  <label>
                    Sampling Rate
                    <select value={slideFps} onChange={(e) => setSlideFps(Number(e.target.value))}>
                      <option value={0.5}>0.5 FPS (Faster, broad slides)</option>
                      <option value={1.0}>1.0 FPS (Recommended)</option>
                      <option value={2.0}>2.0 FPS (High precision)</option>
                    </select>
                  </label>
                  <label>
                    Sensitivity
                    <select value={slideSensitivity} onChange={(e) => setSlideSensitivity(Number(e.target.value))}>
                      <option value={0.01}>High (Detect subtle changes)</option>
                      <option value={0.02}>Medium (Recommended)</option>
                      <option value={0.04}>Low (Major transitions only)</option>
                    </select>
                  </label>
                  <label>
                    Resolution
                    <select value={slideWidth} onChange={(e) => setSlideWidth(Number(e.target.value))}>
                      <option value={1280}>720p / 1280px (Standard)</option>
                      <option value={1920}>1080p / 1920px (Maximum quality)</option>
                    </select>
                  </label>
                  <label>
                    Min Slide Interval
                    <select value={slideMinInterval} onChange={(e) => setSlideMinInterval(Number(e.target.value))}>
                      <option value={1.0}>1.0 second</option>
                      <option value={1.5}>1.5 seconds (Recommended)</option>
                      <option value={3.0}>3.0 seconds</option>
                    </select>
                  </label>
                </div>
                <div className="settings-checkbox">
                  <input
                    type="checkbox"
                    id="dedupe"
                    checked={slideDedupe}
                    onChange={(e) => setSlideDedupe(e.target.checked)}
                  />
                  <label htmlFor="dedupe">Filter repeated boards during extraction</label>
                </div>
                <button
                  className="primary-btn"
                  style={{ width: 'fit-content', marginTop: '6px' }}
                  onClick={triggerSlideExtract}
                  disabled={slideBusy || extracting}
                >
                  {slideBusy ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />} Start Extraction
                  with these settings
                </button>
              </div>
            )}

            {slideJob && (slideJob.status === 'processing' || slideJob.status === 'pending') && (
              <div className="slides-progress-card">
                <div className="progress-topline" role="status">
                  <span className="progress-stage-title">
                    <LoaderCircle className="spin" size={17} />
                    Stage: {slideJob.current_stage.replace(/_/g, ' ').toUpperCase()}
                  </span>
                  <span className="progress-pct">{Math.floor(slideJob.progress)}%</span>
                </div>
                <button
                  className="secondary-btn"
                  onClick={() =>
                    runAction(async () => {
                      await api.post('/videos/' + video.id + '/slides/cancel')
                      boards.restart()
                    })
                  }
                >
                  Cancel extraction
                </button>
                <progress aria-label="Board extraction progress" max={100} value={slideJob.progress} />
                <div className="progress-details">
                  <span>
                    Frames analyzed: <b>{slideJob.total_frames_processed}</b>
                  </span>
                  <span>
                    Unique slides detected: <b>{slideJob.total_slides_detected}</b>
                  </span>
                  <span>
                    Status: <b>{slideJob.status}</b>
                  </span>
                </div>
              </div>
            )}

            {slideJob?.status === 'failed' && (
              <div
                role="alert"
                className="inline-error"
                style={{
                  padding: '14px 18px',
                  borderRadius: '10px',
                  background: '#3b1c26',
                  border: '1px solid #783447',
                  display: 'flex',
                  alignItems: 'flex-start',
                  justifyContent: 'space-between',
                  gap: '15px',
                }}
              >
                <div>
                  <b style={{ display: 'block', fontSize: '13px', marginBottom: '4px' }}>Slide Extraction Failed</b>
                  <span style={{ fontSize: '11px', lineHeight: '1.5', color: '#ffc1c9' }}>
                    {slideJob.error_message}
                  </span>
                </div>
                <button className="primary-btn" onClick={triggerSlideExtract} disabled={slideBusy}>
                  <RefreshCw size={14} /> Retry
                </button>
              </div>
            )}

            {slides.length === 0 && slideJob?.status !== 'processing' && slideJob?.status !== 'pending' && (
              <div className="empty-state" style={{ padding: '40px 20px' }}>
                <div className="empty-icon" style={{ background: '#252144', color: '#a699ff' }}>
                  <Presentation size={24} />
                </div>
                <h3>Review classroom boards and slides</h3>
                <p style={{ maxWidth: '480px', margin: '8px auto 20px' }}>
                  Capture complete board states, then choose which original frames to include in your notes.
                </p>
                <div style={{ display: 'flex', gap: '10px', justifyContent: 'center' }}>
                  <button className="primary-btn" onClick={triggerSlideExtract} disabled={slideBusy}>
                    {slideBusy ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={15} />} Extract Slides
                  </button>
                  <button className="secondary-btn" onClick={() => setShowSettings(!showSettings)}>
                    <SlidersHorizontal size={14} /> Configure Settings
                  </button>
                </div>
              </div>
            )}

            {slides.length > 0 && (
              <div className="slide-grid">
                {slides.map((slide, idx) => {
                  const topic =
                    chapters.find((c) => c.start <= slide.timestamp_seconds && slide.timestamp_seconds < c.end)
                      ?.title ||
                    slide.ocr_text?.split('\n').find((line) => line.length > 4 && !/^[A-Z0-9 /]+$/.test(line)) ||
                    segments.find((s) => s.start <= slide.timestamp_seconds && s.end >= slide.timestamp_seconds)?.text
                  const isActive =
                    activeTime >= slide.timestamp_seconds &&
                    (idx === slides.length - 1 || activeTime < slides[idx + 1].timestamp_seconds)
                  return (
                    <div key={slide.id} className={`slide-card ${isActive ? 'active-slide' : ''}`}>
                      <button
                        className="slide-thumb-wrap"
                        onClick={() => setLightboxIndex(idx)}
                      >
                        <span className="sr-only">Preview </span>
                        <img
                          src={slideThumbnailUrl(video.id, slide.id)}
                          alt=""
                          loading="lazy"
                        />
                        <span className="slide-num-chip">SLIDE {String(slide.slide_index).padStart(2, '0')}</span>
                        <span className="slide-time-chip">
                          <Clock3 size={11} aria-hidden="true" /> {slide.timestamp_formatted}
                        </span>
                        <span className="slide-overlay-btn" aria-hidden="true">
                          <Maximize2 size={24} />
                        </span>
                      </button>
                      <div className="slide-card-body">
                        <label className="check-row">
                          <input
                            type="checkbox"
                            disabled={busy}
                            checked={slide.included}
                            onChange={() => toggleBoard(slide)}
                          />
                          Include
                        </label>
                        <div className="slide-card-actions">
                          <button onClick={() => seek(slide.timestamp_seconds)} title="Seek video to this slide">
                            <Play size={11} /> Jump to time
                          </button>
                          <a
                            href={slideImageUrl(video.id, slide.id)}
                            download={`slide_${slide.slide_index}.jpg`}
                            target="_blank"
                            rel="noreferrer"
                            title="Download this image"
                          >
                            <Download size={12} />
                          </a>
                        </div>
                      </div>
                      <div className="board-caption">
                        <strong>{topic || 'Board ' + slide.slide_index}</strong>
                        <details>
                          <summary>Board text</summary>
                          <p dir="auto">{slide.ocr_text || 'Unclear or OCR unavailable'}</p>
                        </details>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}

            {lightboxIndex !== null && slides[lightboxIndex] && (
              <dialog className="slide-lightbox-backdrop" aria-label="Board preview" ref={dialog}
                onClick={(event) => { if (event.target === event.currentTarget) dialog.current?.close() }}
                onClose={() => setLightboxIndex(null)}
                onKeyDown={(event) => {
                  if (event.key === 'ArrowRight') setLightboxIndex(Math.min(slides.length - 1, lightboxIndex + 1))
                  if (event.key === 'ArrowLeft') setLightboxIndex(Math.max(0, lightboxIndex - 1))
                }}>
                <div className="slide-lightbox-modal">
                  <div className="lightbox-header">
                    <div role="status"><b>
                      <Presentation size={18} color="#9b8cff" />
                      Slide {slides[lightboxIndex].slide_index} of {slides.length}
                      <span className="slide-time-chip" style={{ position: 'static' }}>
                        <Clock3 size={11} /> {slides[lightboxIndex].timestamp_formatted}
                      </span>
                    </b></div>
                    <div className="lightbox-header-actions">
                      <button
                        aria-label="Close preview"
                        className="icon-button"
                        onClick={() => dialog.current?.close()}
                      >
                        <X size={18} />
                      </button>
                    </div>
                  </div>
                  <div className="lightbox-image-area">
                    <img
                      src={slideImageUrl(video.id, slides[lightboxIndex].id)}
                      alt={`Slide ${slides[lightboxIndex].slide_index}`}
                    />
                      <button
                        disabled={lightboxIndex === 0}
                        className="lightbox-nav-btn prev"
                        onClick={() => setLightboxIndex(lightboxIndex - 1)}
                        title="Previous slide (Left Arrow)"
                      >
                        <ChevronLeft size={22} />
                      </button>
                      <button
                        disabled={lightboxIndex === slides.length - 1}
                        className="lightbox-nav-btn next"
                        onClick={() => setLightboxIndex(lightboxIndex + 1)}
                        title="Next slide (Right Arrow)"
                      >
                        <ChevronRight size={22} />
                      </button>
                  </div>
                  <div className="lightbox-footer">
                    <span>Use Left/Right arrow keys to navigate · Esc to close</span>
                    <div style={{ display: 'flex', gap: '8px' }}>
                      <button
                        className="lightbox-footer-btn"
                        onClick={() => {
                          seek(slides[lightboxIndex].timestamp_seconds)
                          dialog.current?.close()
                        }}
                      >
                        <Play size={12} /> Jump to {slides[lightboxIndex].timestamp_formatted} in Video
                      </button>
                      <a
                        className="lightbox-footer-btn"
                        href={slideImageUrl(video.id, slides[lightboxIndex].id)}
                        download={`slide_${slides[lightboxIndex].slide_index}.jpg`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <Download size={12} /> Download Slide
                      </a>
                    </div>
                  </div>
                </div>
              </dialog>
            )}
          </div>
        )}

        {activeTab === 'translate' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile blue">
                <Languages size={20} />
              </div>
              <div>
                <div className="eyebrow">MULTILINGUAL ENGINE</div>
                <h2>Translate the transcript</h2>
                <p>Translate each timestamped segment while keeping its timing aligned with the original video.</p>
              </div>
            </div>
            <div className="control-row">
              <label>
                Target language
                <select
                  disabled={busy}
                  value={targetLanguage}
                  onChange={(e) => {
                    setTargetLanguage(e.target.value)
                    translationBatches.clear()
                  }}
                >
                  {languages.map(([code, label]) => (
                    <option key={code} value={code}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="primary-btn"
                onClick={translate}
                disabled={!isReady || !segments.length || busy || llm === 'excerpts'}
              >
                <WandSparkles size={16} />{' '}
                {translationBatches.running
                  ? 'Translating…'
                  : translationBatches.paused && translationBatches.progress
                    ? 'Resume translation'
                    : 'Translate transcript'}
              </button>
            </div>
            {llm === 'excerpts' && (
              <p className="inline-error">
                Translation needs a model. Run the local model setup in the README and restart the API.
              </p>
            )}
            {targetLanguage === 'hinglish' && (
              <p className="note-hint">
                Hindi in Roman letters with familiar English terms. For example, “Is formula mein x ki value kya hai?”
              </p>
            )}
            {llm === 'local' && !translationBatches.progress && (
              <p className="note-hint">
                Translation runs on this computer. Long lectures save in batches. Keep this video open or return to
                resume.
              </p>
            )}
            <GenerationProgress batches={translationBatches} unit="captions" />
            <div className="language-tabs">
              <button
                className={selectedLanguage === 'original' ? 'selected' : ''}
                onClick={() => loadTranslation('original')}
              >
                Original · {currentVideo.language || 'auto'}
              </button>
              {translationLanguages.map((code) => (
                <button
                  key={code}
                  className={selectedLanguage === code ? 'selected' : ''}
                  onClick={() => loadTranslation(code)}
                >
                  {languages.find(([c]) => c === code)?.[1] || code}
                </button>
              ))}
            </div>
            <div className="note-downloads">
              <div className="search-box">
                <Search size={15} />
                <input
                  aria-label="Search current language"
                  placeholder="Search this language"
                  value={translatedSearch}
                  onChange={(e) => setTranslatedSearch(e.target.value)}
                />
              </div>
              <button
                className="secondary-btn"
                onClick={() => runAction(() => downloadExport(video.id, 'transcript', 'pdf', selectedLanguage))}
              >
                Transcript PDF
              </button>
              <button className="secondary-btn" onClick={() => setActiveTab('subtitles')}>
                SRT / VTT
              </button>
            </div>
            <div className="translation-list">
              {displayedSegments
                .filter((s) => s.text.toLowerCase().includes(translatedSearch.toLowerCase()))
                .map((segment, index) => (
                  <div className="translation-row" key={index}>
                    <button onClick={() => seek(segment.start)}>{formatTime(segment.start)}</button>
                    <p>{segment.text}</p>
                  </div>
                ))}
              {selectedLanguage !== 'original' && !translation.length && (
                <p className="muted">Choose a language tab to load or generate its translation.</p>
              )}
            </div>
          </div>
        )}
        {activeTab === 'summary' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile purple">
                <Sparkles size={20} />
              </div>
              <div>
                <div className="eyebrow">AI SUMMARIZATION</div>
                <h2>Get the key ideas</h2>
                <p>
                  Generate grounded summaries from your transcript. Long transcripts are processed in sections before
                  the final summary.
                </p>
              </div>
            </div>
            <div className="control-row">
              <label>
                Summary style
                <select value={summaryKind} onChange={(e) => setSummaryKind(e.target.value)}>
                  <option value="short">Short summary</option>
                  <option value="detailed">Detailed summary</option>
                  <option value="bullet-point">Bullet-point summary</option>
                  <option value="key takeaways">Key takeaways</option>
                  <option value="beginner-friendly">Beginner-friendly explanation</option>
                  <option value="technical">Technical summary</option>
                  <option value="revision">Revision summary</option>
                </select>
              </label>
              <label>
                Language
                <select value={summaryLanguage} onChange={(e) => setSummaryLanguage(e.target.value)}>
                  <option value="original">Original language</option>
                  {languages.map(([c, n]) => (
                    <option key={c} value={c}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              <button className="primary-btn" onClick={createSummary} disabled={!isReady || busy}>
                <Sparkles size={16} /> Generate summary
              </button>
            </div>
            {summary ? (
              <div className="generated-content">
                <div className="generated-head">
                  <b>Generated summary</b>
                  <button className="secondary-btn" onClick={() => navigator.clipboard.writeText(summary)}>
                    <FileText size={14} /> Copy
                  </button>
                </div>
                <div className="prose-text">{summary}</div>
              </div>
            ) : (
              <div className="empty-state compact">
                <div className="empty-icon">
                  <Sparkles size={22} />
                </div>
                <p>Your summary will appear here.</p>
              </div>
            )}
          </div>
        )}
        {activeTab === 'chat' && (
          <div className="chat-view">
            <div className="chat-main">
              <div className="panel-header">
                <div>
                  <div className="eyebrow">RETRIEVAL-AUGMENTED GENERATION</div>
                  <h2>Ask this video</h2>
                  <p className="muted">Sources include speech and readable board text. Select a time to replay it.</p>
                </div>
                <div className="chat-header-tools">
                  {scopePicker}
                  <select
                    aria-label="Answer language"
                    value={chatLanguage}
                    onChange={(e) => setChatLanguage(e.target.value)}
                  >
                    <option value="auto">Auto detect</option>
                    {languages.map(([code, label]) => (
                      <option key={code} value={code}>
                        {label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="chat-messages" ref={messagesRef} role="log" tabIndex={0} aria-label="Conversation">
                {chat.length ? (
                  chat.map((message, index) => (
                    <div className={`chat-message ${message.role}`} key={index}>
                      <div className="chat-avatar">
                        {message.role === 'assistant' ? <BrainCircuit size={16} /> : 'You'}
                      </div>
                      <div className="chat-bubble">
                        <p>{message.content}</p>
                        {message.sources?.length ? (
                          <div className="source-list">
                            <b>Retrieved video moments</b>
                            {message.sources.map((source, i) => (
                              <button key={i} onClick={() => seek(source.seek ?? source.start)}>
                                {source.slide_id && (
                                  <img
                                    loading="lazy"
                                    src={slideThumbnailUrl(video.id, source.slide_id)}
                                    alt="Related board"
                                  />
                                )}
                                <Clock3 size={12} /> [{i + 1}]{' '}
                                {source.source === 'board' ? 'OCR' : source.source === 'image' ? 'Board' : 'Speech'} ·{' '}
                                {formatTime(source.seek ?? source.start)}{' '}
                                <span>
                                  {source.text.slice(0, 130)}
                                  {source.text.length > 130 ? '…' : ''}
                                </span>
                              </button>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ))
                ) : (
                  <div className="chat-empty">
                    <div className="empty-icon">
                      <MessageSquareText size={24} />
                    </div>
                    <h3>Start a conversation with your video</h3>
                    <p>Ask for an explanation, a definition, or the timestamp where a topic is discussed.</p>
                    <div className="suggested-questions">
                      <button onClick={() => setQuestion('What are the main ideas in this video?')}>
                        What are the main ideas?
                      </button>
                      <button onClick={() => setQuestion('Explain the most difficult concept in simple language.')}>
                        Explain a difficult concept
                      </button>
                      <button onClick={() => setQuestion('Give me the key takeaways from this video.')}>
                        Give me key takeaways
                      </button>
                    </div>
                  </div>
                )}
              </div>
              {busy && (
                <div role="status" className="chat-loading">
                  <LoaderCircle size={14} className="spin" /> Checking sources…
                </div>
              )}
              {!!chat.length && (
                <div className="suggested-questions">
                  <button onClick={() => setQuestion('Explain that in simpler terms')}>Simplify</button>
                  <button onClick={() => setQuestion('Show the board for this topic')}>Find the board</button>
                </div>
              )}
              <form
                className="chat-input-row"
                onSubmit={(e) => {
                  e.preventDefault()
                  sendQuestion()
                }}
              >
                <input
                  aria-label="Ask about this video"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="Ask anything about this video…"
                  disabled={!isReady}
                />
                <button
                  className="primary-btn"
                  aria-label="Send question"
                  disabled={!isReady || busy || !question.trim()}
                >
                  <Send size={16} />
                </button>
              </form>
            </div>
            <aside className="chat-side">
              <div className="aside-card">
                <div className="icon-tile purple">
                  <BrainCircuit size={18} />
                </div>
                <h3>How RAG answers</h3>
                <ol className="rag-steps">
                  <li>
                    <b>Embed</b>
                    <span>When available, multilingual embeddings match related ideas.</span>
                  </li>
                  <li>
                    <b>Retrieve</b>
                    <span>Keyword and semantic results are combined for this video.</span>
                  </li>
                  <li>
                    <b>Generate</b>
                    <span>Answers cite the supplied evidence. With no model, you see matching excerpts.</span>
                  </li>
                </ol>
              </div>
              <div className="aside-card">
                <h3>Good questions</h3>
                <p>
                  Ask about definitions, comparisons, examples, conclusions, or specific moments. The assistant will say
                  when the transcript does not contain enough evidence.
                </p>
              </div>
            </aside>
          </div>
        )}
        {activeTab === 'study' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile amber">
                <BookOpen size={20} />
              </div>
              <div>
                <div className="eyebrow">AI STUDY ASSISTANT</div>
                <h2>Turn the video into study material</h2>
                <p>Generate transcript-grounded learning resources with source timestamps when available.</p>
              </div>
            </div>
            <div className="control-row">
              <label>
                Material type
                <select
                  value={studyKind}
                  onChange={(e) => {
                    setStudyKind(e.target.value)
                    setStudyResult(null)
                  }}
                >
                  <option value="notes">Comprehensive study notes</option>
                  <option value="mcqs">MCQ practice questions</option>
                  <option value="flashcards">Flashcards</option>
                  <option value="viva">Viva questions</option>
                  <option value="short-answer">Short answers</option>
                  <option value="formulas">Formula sheet</option>
                  <option value="revision">Exam revision</option>
                  <option value="topics">Topic explanations</option>
                  <option value="definitions">Key definitions</option>
                  <option value="timestamps">Important timestamps</option>
                  <option value="chapters">Chapter summaries</option>
                </select>
              </label>
              <label>
                Output language
                <select value={studyLanguage} onChange={(e) => setStudyLanguage(e.target.value)}>
                  <option value="original">Original language</option>
                  {languages.map(([c, n]) => (
                    <option value={c} key={c}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Difficulty
                <select value={difficulty} onChange={(e) => setDifficulty(e.target.value)}>
                  <option value="easy">Easy</option>
                  <option value="medium">Medium</option>
                  <option value="hard">Hard</option>
                  <option value="mixed">Mixed</option>
                </select>
              </label>
              <label>
                Count
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={count}
                  onChange={(e) => setCount(Math.min(50, Math.max(1, Number(e.target.value))))}
                  disabled={!['viva', 'flashcards', 'mcqs', 'short-answer'].includes(studyKind)}
                />
              </label>
              <button className="primary-btn" onClick={createStudy} disabled={!isReady || busy}>
                <WandSparkles size={16} /> Generate material
              </button>
            </div>
            {studyResult ? (
              <div className="generated-content">
                <div className="generated-head">
                  <b>{studyKind.toUpperCase()}</b>
                  <button
                    className="secondary-btn"
                    onClick={() =>
                      navigator.clipboard.writeText(
                        typeof studyResult === 'string' ? studyResult : JSON.stringify(studyResult, null, 2),
                      )
                    }
                  >
                    <FileText size={14} /> Copy
                  </button>
                </div>
                <StudyResult data={studyResult} onSeek={seek} />
              </div>
            ) : (
              <div className="empty-state compact">
                <div className="empty-icon">
                  <BookOpen size={22} />
                </div>
                <p>Choose a learning format and generate your study material.</p>
              </div>
            )}
          </div>
        )}
        {activeTab === 'chapters' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile blue">
                <ListVideo size={20} />
              </div>
              <div>
                <div className="eyebrow">AUTOMATIC CHAPTERING</div>
                <h2>Navigate by topic</h2>
                <p>Detect meaningful topic sections and jump directly to the relevant moment.</p>
              </div>
              <label className="chapter-language">
                Chapter language
                <select value={chapterLanguage} onChange={(e) => setChapterLanguage(e.target.value)}>
                  <option value="original">Original language</option>
                  {languages.map(([code, label]) => (
                    <option key={code} value={code}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <button className="primary-btn" onClick={createChapters} disabled={!isReady || busy}>
                <WandSparkles size={16} /> Generate chapters
              </button>
            </div>
            <div className="chapter-list">
              {chapters.map((chapter, i) => (
                <button className="chapter-item" key={i} onClick={() => seek(chapter.start)}>
                  <span className="chapter-index">{String(i + 1).padStart(2, '0')}</span>
                  <div>
                    <b>{chapter.title}</b>
                    <p>{chapter.summary}</p>
                    <small>
                      {formatTime(chapter.start)} – {formatTime(chapter.end)}
                    </small>
                  </div>
                  <ChevronRight size={17} />
                </button>
              ))}
              {!chapters.length && (
                <div className="empty-state compact">
                  <p>No chapters generated yet.</p>
                </div>
              )}
            </div>
          </div>
        )}
        {activeTab === 'subtitles' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile blue">
                <Subtitles size={20} />
              </div>
              <div>
                <div className="eyebrow">TIMESTAMP-SYNCHRONIZED CAPTIONS</div>
                <h2>Download subtitles</h2>
                <p>Subtitles retain the time ranges of the original transcript segments.</p>
              </div>
            </div>
            <div className="control-row">
              <label>
                Subtitle language
                <select value={selectedLanguage} onChange={(e) => loadTranslation(e.target.value)}>
                  <option value="original">Original ({currentVideo.language || 'auto'})</option>
                  {translationLanguages.map((code) => (
                    <option value={code} key={code}>
                      {languages.find(([c]) => c === code)?.[1] || code}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Format
                <select value={subFormat} onChange={(e) => setSubFormat(e.target.value)}>
                  <option value="srt">SRT</option>
                  <option value="vtt">WebVTT</option>
                </select>
              </label>
              <button className="primary-btn" onClick={() => runAction(downloadSubtitle)} disabled={!isReady}>
                <ArrowDownToLine size={16} /> Download subtitles
              </button>
            </div>
            <div className="info-callout">
              <Subtitles size={18} />
              <p>
                Translated subtitle text is aligned to the original segment timestamps. Translation may change sentence
                length, so review the subtitle timing before publishing.
              </p>
            </div>
          </div>
        )}
        {activeTab === 'export' && (
          <div className="feature-view">
            <div className="feature-intro">
              <div className="icon-tile purple">
                <ArrowDownToLine size={20} />
              </div>
              <div>
                <div className="eyebrow">EXPORT CENTER</div>
                <h2>Download lecture material</h2>
                <p>Choose a PDF or customize another export below.</p>
              </div>
            </div>
            <div className="note-downloads">
              <QuickNotesButton videoId={video.id} title={currentVideo.title} />
              <button
                className="primary-btn"
                onClick={() => runAction(() => downloadExport(video.id, 'transcript', 'pdf'))}
                disabled={busy || !segments.length}
              >
                Original transcript PDF
              </button>
              <button
                className="secondary-btn"
                onClick={() => runAction(() => downloadSlidePdf(video.id))}
                disabled={busy || !included}
              >
                Board-only PDF
              </button>
              <button
                className="secondary-btn"
                onClick={() =>
                  runAction(async () => {
                    try {
                      await downloadExport(video.id, 'notes', 'pdf', notesLanguage)
                    } catch (e: any) {
                      if (![404, 409].includes(e.response?.status)) throw e
                      setActiveTab('notes')
                    }
                  })
                }
                disabled={busy}
              >
                Complete AI Lecture Notes PDF · {notesLanguage}
              </button>
            </div>
            <div className="control-row">
              <label>
                Content
                <select value={exportKind} onChange={(e) => setExportKind(e.target.value)}>
                  <option value="transcript">Transcript</option>
                  <option value="summary">Latest summary</option>
                  <option value="study">Latest study material</option>
                  <option value="chat">Chat history</option>
                </select>
              </label>
              <label>
                File format
                <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value)}>
                  <option value="pdf">PDF</option>
                  <option value="docx">DOCX</option>
                  <option value="txt">TXT</option>
                  <option value="md">Markdown</option>
                </select>
              </label>
              <label>
                Language
                <select value={selectedLanguage} onChange={(e) => loadTranslation(e.target.value)}>
                  <option value="original">Original</option>
                  {translationLanguages.map((code) => (
                    <option value={code} key={code}>
                      {languages.find(([c]) => c === code)?.[1] || code}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="primary-btn"
                onClick={() => runAction(() => downloadExport(video.id, exportKind, exportFormat, selectedLanguage))}
                disabled={busy}
              >
                <ArrowDownToLine size={16} /> Download file
              </button>
            </div>
            <div className="export-grid">
              <div>
                <FileText size={20} />
                <b>Transcript</b>
                <span>Timestamped source text</span>
              </div>
              <div>
                <Sparkles size={20} />
                <b>Summary</b>
                <span>AI-generated key ideas</span>
              </div>
              <div>
                <BookOpen size={20} />
                <b>Study pack</b>
                <span>Notes and question sets</span>
              </div>
              <div>
                <MessageSquareText size={20} />
                <b>Chat history</b>
                <span>Questions and grounded answers</span>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  )
}

function StudyResult({ data, onSeek }: { data: any; onSeek: (time: number) => void }) {
  const content = data?.content ?? data
  const sources = data?.sources || []
  if (content?.markdown)
    return (
      <>
        <div className="prose-text">{content.markdown}</div>
        <StudySources sources={sources} onSeek={onSeek} />
      </>
    )
  const rows = Array.isArray(content) ? content : []
  if (!rows.length)
    return (
      <>
        <pre className="json-output">{JSON.stringify(content, null, 2)}</pre>
        <StudySources sources={sources} onSeek={onSeek} />
      </>
    )
  return (
    <>
      <div className="study-items">
        {rows.map((item: any, index: number) => (
          <article className="study-item" key={index}>
            <div className="study-item-top">
              <span>ITEM {String(index + 1).padStart(2, '0')}</span>
              {item.timestamp !== undefined && (
                <button onClick={() => onSeek(Number(item.timestamp))}>
                  <Clock3 size={12} /> {formatTime(Number(item.timestamp))}
                </button>
              )}
            </div>
            <h3>{item.question || item.front || `Card ${index + 1}`}</h3>
            {item.options && (
              <ol className="option-list">
                {item.options.map((option: string, i: number) => (
                  <li key={i}>{option}</li>
                ))}
              </ol>
            )}
            {(item.answer || item.back) && (
              <details>
                <summary>Reveal answer and explanation</summary>
                <p>{item.answer || item.back}</p>
                {item.explanation && <p className="muted">{item.explanation}</p>}
              </details>
            )}
            {item.difficulty && <span className="difficulty-tag">{item.difficulty}</span>}
          </article>
        ))}
      </div>
      <StudySources sources={sources} onSeek={onSeek} />
    </>
  )
}

function StudySources({ sources, onSeek }: { sources: any[]; onSeek: (time: number) => void }) {
  if (!sources.length) return null
  return (
    <div className="study-sources">
      <b>RAG source moments</b>
      {sources.map((source, index) => (
        <button key={index} onClick={() => onSeek(source.start)}>
          <Clock3 size={12} /> {formatTime(source.start)}–{formatTime(source.end)}{' '}
          <span>
            {source.text.slice(0, 145)}
            {source.text.length > 145 ? '…' : ''}
          </span>
        </button>
      ))}
    </div>
  )
}
