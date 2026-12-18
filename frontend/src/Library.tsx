import { useRef, useState, type FormEvent } from 'react'
import {
  AlertCircle, ArrowRight, Check, Clock3, Film, HardDrive, Languages, Link2, LoaderCircle,
  Play, Search, Trash2, UploadCloud,
} from 'lucide-react'
import { QuickNotesButton } from './QuickNotesButton'
import { Signal } from './StudioArt'

export type VideoItem = {
  id: string
  title: string
  source_type: string
  source_url?: string
  thumbnail_url?: string
  duration?: number
  language?: string
  status: string
  rag_status: string
  error_message?: string
  stage?: string
  progress?: number
  created_at?: string
}

export function formatTime(value = 0) {
  const s = Math.max(0, Math.floor(value))
  const h = Math.floor(s / 3600),
    m = Math.floor((s % 3600) / 60),
    sec = s % 60
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
    : `${m}:${String(sec).padStart(2, '0')}`
}

export type Usage = {
  used_bytes: number
  reserved_bytes?: number
  resumable_max_bytes?: number
  limit_bytes: number
  active_jobs: number
  job_limit: number
  unmeasured_files: number
}

function bytes(size: number) {
  const i = Math.max(0, Math.min(4, Math.floor(Math.log2(size || 1) / 10)))
  return (size / 1024 ** i).toLocaleString(undefined, { maximumFractionDigits: 1 }) + ' ' + ['B', 'KiB', 'MiB', 'GiB', 'TiB'][i]
}

export function Quota({ usage }: { usage: Usage | null }) {
  if (!usage) return <p className="usage">Storage usage unavailable</p>
  const { used_bytes, limit_bytes, active_jobs, job_limit, unmeasured_files } = usage
  return (
    <div className="usage">
      <b><HardDrive size={16} /> Storage</b>
      {limit_bytes > 0 && <meter aria-label="Storage used" value={used_bytes} max={limit_bytes} />}
      <span>{bytes(used_bytes)} {limit_bytes > 0 ? 'of ' + bytes(limit_bytes) : 'used'}</span>
      {!!usage.reserved_bytes && <span>{bytes(usage.reserved_bytes)} reserved</span>}
      {unmeasured_files > 0 && <span>Not counted: {unmeasured_files} files</span>}
      <span>{active_jobs}{job_limit > 0 ? ' of ' + job_limit : ''} active jobs</span>
    </div>
  )
}

export function isProcessing(video: VideoItem) {
  return ['queued', 'pending', 'processing', 'retrying'].includes(video.status)
}

export function stageLabel(video: VideoItem) {
  return (video.stage || video.status).replace(/_/g, ' ')
}

type DashboardProps = {
  videos: VideoItem[]
  loading: boolean
  fetching: boolean
  onAdd: (file?: File, url?: string) => Promise<void>
  onOpen: (video: VideoItem) => void
  onDelete: (video: VideoItem) => void
  usage: Usage | null
  filter: { search: string; status: string }
  onFilter: (values: DashboardProps['filter']) => void
}

export function Dashboard({ videos, loading, fetching, onAdd, onOpen, onDelete, usage, filter, onFilter }: DashboardProps) {
  const [url, setUrl] = useState('')
  const [dragging, setDragging] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const { search, status } = filter
  const query = search.trim().toLowerCase()
  const filtered = videos.filter((video) =>
    (!status || (status === 'working' ? isProcessing(video) : video.status === status)) &&
    [video.title, video.language, video.source_type].some((text) => text?.toLowerCase().includes(query)),
  )
  const submitUrl = (e: FormEvent) => {
    e.preventDefault()
    if (url.trim() && !loading) void onAdd(undefined, url.trim())
  }
  const upload = (file?: File) => {
    if (file && !loading) void onAdd(file)
  }
  return (
    <div className="page-content dashboard-page">
      <div className="page-heading">
        <div>
          <h1>My library</h1>
          <p>Bring a lecture in. Review the transcript, original boards and notes together.</p>
        </div>
      </div>
      <section className="ingest-grid" id="upload-card" aria-label="Add a video">
        <div
          className={`upload-card ${dragging ? 'dragging' : ''}`}
          onDragOver={(e) => {
            e.preventDefault()
            if (!loading) setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            upload(e.dataTransfer.files[0])
          }}
        >
          <div className="ingest-title">
            <div className="icon-tile purple"><UploadCloud size={21} /></div>
            <h2>Upload a video</h2>
          </div>
          <p>Drop an MP4, MOV, AVI, MKV or WebM here.</p>
          <button className="primary-btn" id="choose-video" onClick={() => inputRef.current?.click()} disabled={loading}>
            Choose video file <ArrowRight size={16} />
          </button>
          <input
            ref={inputRef}
            type="file"
            accept="video/mp4,video/quicktime,video/x-msvideo,video/x-matroska,video/webm,.mkv"
            hidden
            onChange={(e) => {
              upload(e.target.files?.[0])
              e.target.value = ''
            }}
          />
        </div>
        <div className="url-card">
          <div className="ingest-title">
            <div className="icon-tile blue"><Link2 size={21} /></div>
            <h2>Import a link</h2>
          </div>
          <p>Use a public YouTube or direct video URL.</p>
          <form onSubmit={submitUrl} className="url-form">
            <input
              type="url"
              aria-label="Public video URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://…"
              required
            />
            <button className="secondary-btn" disabled={loading || !url.trim()}>
              Import <ArrowRight size={15} />
            </button>
          </form>
        </div>
      </section>
      <div className="mobile-usage"><Quota usage={usage} /></div>
      <section className="library-section" aria-label="Your videos">
        <div className="section-heading">
          <h2>Your videos <span className="count-pill">{videos.length}</span></h2>
          <div className="library-tools">
            <label className="search-box">
              <Search size={17} />
              <input type="search" aria-label="Search your library" value={search}
                onChange={(e) => onFilter({ ...filter, search: e.target.value })} placeholder="Search your library" />
            </label>
            <select aria-label="Filter videos by status" value={status}
              onChange={(e) => onFilter({ ...filter, status: e.target.value })}>
              <option value="">All statuses</option>
              <option value="ready">Ready</option>
              <option value="working">Processing</option>
              <option value="failed">Failed</option>
            </select>
          </div>
        </div>
        <span className="sr-only" role="status">
          {fetching ? 'Loading library…' : `${filtered.length} of ${videos.length} videos shown. ${videos.filter(isProcessing).length} processing.`}
        </span>
        {fetching ? (
          <div className="video-grid skeleton" aria-hidden="true"><div /><div /><div /></div>
        ) : filtered.length ? (
          <div className="video-grid">
            {filtered.map((video) => (
              <VideoCard key={video.id} video={video} onOpen={() => onOpen(video)} onDelete={() => onDelete(video)} />
            ))}
          </div>
        ) : (
          <div className="empty-state">
            <div className="empty-icon"><Film size={24} /></div>
            <h3>{videos.length ? 'No matching videos' : 'Your first lecture goes here'}</h3>
            {videos.length
              ? <button className="secondary-btn" onClick={() => onFilter({ search: '', status: '' })}>Clear search and filters</button>
              : <p>Upload a video or paste a public link to start a transcript.</p>}
          </div>
        )}
      </section>
    </div>
  )
}

function VideoCard({ video, onOpen, onDelete }: { video: VideoItem; onOpen: () => void; onDelete: () => void }) {
  const [imageError, setImageError] = useState(false)
  const ready = video.status === 'ready'
  const working = isProcessing(video)
  const variant = video.id.charCodeAt(video.id.length - 1) % 3
  return (
    <article className="video-card">
      <button className="video-thumb" id={'open-' + video.id} onClick={onOpen}>
        <span className="sr-only">Open {video.title}</span>
        {video.thumbnail_url && !imageError ? (
          <img src={video.thumbnail_url} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setImageError(true)} />
        ) : (
          <span className={'thumb-placeholder artwork-' + variant}><Signal variant={variant} /></span>
        )}
        <span className="play-mark"><Play fill="currentColor" size={17} /></span>
        {!!video.duration && <span className="time-label">{formatTime(video.duration)}</span>}
      </button>
      <div className="video-card-body">
        <h3><button className="video-title" onClick={onOpen} title={video.title}>{video.title}</button></h3>
        <div className="video-meta">
          <span className={`status-chip ${ready ? 'ready' : working ? 'working' : 'failed'}`}>
            {ready ? <Check size={13} /> : working ? <LoaderCircle size={13} className="spin" /> : <AlertCircle size={13} />}
            {working ? stageLabel(video) : video.status}
          </span>
          {video.language && <span><Languages size={14} /> {video.language.toUpperCase()}</span>}
          {video.created_at && <span><Clock3 size={13} /> {new Date(video.created_at).toLocaleDateString(undefined, {month: 'short', day: 'numeric'})}</span>}
        </div>
        {working && <progress aria-label={'Processing ' + video.title} max={100} value={video.progress} />}
        {video.error_message && <p className="card-error">{video.error_message}</p>}
        <div className="video-card-footer">
          {ready
            ? <QuickNotesButton videoId={video.id} title={video.title} />
            : <button className="secondary-btn" onClick={onOpen}>View details <ArrowRight size={14} /></button>}
          <button className="icon-button danger-hover" onClick={onDelete} aria-label={'Delete ' + video.title} title="Delete video">
            <Trash2 size={16} />
          </button>
        </div>
      </div>
    </article>
  )
}
