import { useEffect, useState } from 'react'
import { BookOpen, Download, Eye, LoaderCircle, Pencil, RefreshCw } from 'lucide-react'
import { GenerationProgress, useBatches } from './GenerationProgress'
import { QuickNotesButton } from './QuickNotesButton'
import { api, downloadExport, downloadSlidePdf, slideImageUrl } from './lib/api'

type Section = {
  title: string
  start: number
  explanation: string
  mode: string
  board?: { id: number; time: number; timestamp_formatted: string; ocr: string }
  definitions: string[]
  formulas: string[]
  examples: string[]
  observations: string[]
}

type Notes = {
  revision: string
  sections: Section[]
  final: { summary: string; takeaways: string[]; revision: string[]; definitions: string[]; quiz: string[] }
}

function Points({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null
  return (
    <div className="points">
      <h4>{title}</h4>
      <ul>
        {items.map((text, i) => (
          <li key={i}>{text}</li>
        ))}
      </ul>
    </div>
  )
}

export function LectureNotes({
  llm,
  videoId,
  title,
  hasSpeech,
  canExtract,
  extractSlides,
  languages,
  included,
  onSeek,
  openBoards,
  time,
  language,
  changeLanguage,
}: {
  llm: string | null
  videoId: string
  title: string
  hasSpeech: boolean
  canExtract: boolean
  extractSlides: () => Promise<void>
  languages: string[][]
  included: number
  onSeek: (time: number) => void
  openBoards: () => void
  time: (seconds: number) => string
  language: string
  changeLanguage: (language: string) => void
}) {
  const batches = useBatches()
  const [notes, setNotes] = useState<Notes | null>(null)
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [quiz, setQuiz] = useState(false)
  const [mode, setMode] = useState('auto')
  const [draft, setDraft] = useState<{ index: number; title: string; explanation: string } | null>(null)
  const [preview, setPreview] = useState('')
  const [saved, setSaved] = useState(false)
  const path = '/videos/' + videoId + '/notes'

  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview) }, [preview])

  useEffect(() => {
    const controller = new AbortController()
    setNotes(null)
    setPreview('')
    setDraft(null)
    setSaved(false)
    setError('')
    setPending('Checking saved notes…')
    api
      .get(path, { params: { language }, signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setNotes(res.data)
      })
      .catch((e) => {
        if (!controller.signal.aborted && e.response?.status !== 404)
          setError(e.response?.data?.detail || 'Could not open notes.')
      })
      .finally(() => {
        if (!controller.signal.aborted) setPending('')
      })
    return () => controller.abort()
  }, [path, language])

  async function run(label: string, action: () => Promise<void>) {
    setPending(label)
    setSaved(false)
    setError('')
    try {
      await action()
    } catch (e: any) {
      const detail = e.response?.data?.detail
      setError(typeof detail === 'string' ? detail : 'Could not complete the request. Check your changes and try again.')
    } finally {
      setPending('')
    }
  }
  const generate = (section?: number, download = false) =>
    run(section === undefined ? 'Preparing lecture notes…' : 'Updating section…', async () => {
      const affected = section === undefined ? notes?.sections : [notes?.sections[section]]
      if (affected?.some((s) => s?.mode === 'edited') &&
          !window.confirm('Replace your edits with regenerated notes? Saved edits remain in your account export.')) return
      setPreview('')
      const result = await batches.generate(path, { language, section, quiz, mode })
      if (result) {
        setNotes(result)
        if (download) await downloadExport(videoId, 'notes', 'pdf', language)
      }
    })
  const saveSection = () => run('Saving section…', async () => {
    if (!draft || !notes) return
    const { data } = await api.patch<Notes>(path, {
      revision: notes.revision, language, section: draft.index, title: draft.title, explanation: draft.explanation,
    })
    setNotes(data)
    setDraft(null)
    setSaved(true)
  })
  const previewPdf = () => run('Preparing preview…', async () => {
    const { data } = await api.get('/videos/' + videoId + '/export', {
      params: { kind: 'notes', fmt: 'pdf', language }, responseType: 'blob',
    })
    setPreview(URL.createObjectURL(data))
  })
  const busy = Boolean(pending || draft)
  const canGenerate = !busy && (hasSpeech || included > 0) && (llm !== 'excerpts' || language === 'original')
  return (
    <div className="note-studio">
      <header className="note-heading">
        <div>
          <div className="eyebrow">STUDY GUIDE</div>
          <h2>AI Lecture Notes</h2>
          <p className="muted">
            {included
              ? 'Repeated screenshots are grouped together. Check formulas against the original boards.'
              : hasSpeech
                ? 'You can make notes from the transcript now. Extract or select slides to include images.'
                : 'Select at least one slide or wait for the transcript to make notes.'}
          </p>
        </div>
        {canExtract ? (
          <button className="secondary-btn" disabled={busy} onClick={extractSlides}>
            Extract slides
          </button>
        ) : (
          <button className="secondary-btn" disabled={busy} onClick={openBoards}>
            {included} included · Review boards
          </button>
        )}
      </header>
      <div className="note-downloads">
        <QuickNotesButton videoId={videoId} title={title} />
        <span className="note-hint">
          Original slides and timed excerpts in the source language, with space to write.
        </span>
      </div>
      <div className="control-row">
        <label>
          Notes language
          <select
            disabled={busy}
            value={language}
            onChange={(e) => {
              batches.clear()
              changeLanguage(e.target.value)
              setMode('auto')
            }}
          >
            <option value="original">Original language</option>
            {languages.map(([code, name]) => (
              <option value={code} key={code}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Explanations
          <select
            disabled={busy}
            value={mode}
            onChange={(e) => {
              batches.clear()
              setMode(e.target.value)
            }}
          >
            <option value="auto">Use AI when configured</option>
            {language === 'original' && <option value="excerpts">Source excerpts only</option>}
          </select>
        </label>
        <label className="check-row">
          <input
            type="checkbox"
            checked={quiz}
            disabled={busy || mode === 'excerpts' || llm === 'excerpts'}
            onChange={(e) => {
              batches.clear()
              setQuiz(e.target.checked)
            }}
          />{' '}
          Add quiz with AI
        </label>
        <button className="primary-btn" disabled={!canGenerate} onClick={() => generate()}>
          <BookOpen size={16} />
          {batches.paused && batches.progress ? 'Resume notes' : notes ? 'Regenerate notes' : 'Generate notes'}
        </button>
        {!notes && (
          <button className="secondary-btn" disabled={!canGenerate} onClick={() => generate(undefined, true)}>
            <Download size={14} /> Generate &amp; download PDF
          </button>
        )}
      </div>
      <div className="note-downloads">
        <button
          className="secondary-btn"
          disabled={busy || !included}
          onClick={() => run('Preparing boards…', () => downloadSlidePdf(videoId))}
        >
          <Download size={14} />
          Board-only PDF
        </button>
        {notes &&
          <button className="secondary-btn" disabled={busy} onClick={() => preview ? setPreview('') : previewPdf()}>
            <Eye size={14} /> {preview ? 'Close preview' : 'Preview PDF'}
          </button>}
        {notes &&
          ['pdf', 'docx', 'md'].map((fmt) => (
            <button
              key={fmt}
              className="secondary-btn"
              disabled={busy}
              onClick={() => run('Preparing notes…', () => downloadExport(videoId, 'notes', fmt, language))}
            >
              <Download size={14} />
              Complete notes · {fmt.toUpperCase()}
            </button>
          ))}
      </div>
      <GenerationProgress batches={batches} unit="sections" />
      {preview && <iframe title="Lecture notes PDF preview" className="notes-preview" src={preview} />}
      {saved && <p role="status" className="note-hint">Section saved. Your next export will include the changes.</p>}
      {pending && (
        <p role="status">
          <LoaderCircle size={15} className="spin" /> {pending}
        </p>
      )}
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {llm === 'excerpts' && (
        <p className="note-hint">
          For translated notes, install the local model as described in the README and restart the API. Original source
          excerpts are available now.
        </p>
      )}
      {language === 'hinglish' && (
        <p className="note-hint">
          Explanations use Hindi in Roman letters with English technical terms. Board images and OCR stay in the
          original script.
        </p>
      )}
      {llm === 'local' && !notes && (
        <p className="note-hint">
          Notes run locally. Keep this tab open while generating. For long lectures, return with the same settings to
          resume saved sections.
        </p>
      )}
      {notes && (
        <div className="reader">
          <nav aria-label="Lecture contents">
            <b>Contents</b>
            {notes.sections.map((s, i) => (
              <a href={'#section-' + i} key={i}>
                <span>{time(s.start)}</span>
                {s.title}
              </a>
            ))}
            <a href="#revision">Revision guide</a>
          </nav>
          <div>
            {notes.sections.map((s, i) => (
              <article key={i} id={'section-' + i}>
                <div className="note-heading">
                  <button className="timestamp-button" onClick={() => onSeek(s.start)}>
                    {time(s.start)}
                  </button>
                  <div className="section-actions">
                    <button className="secondary-btn" disabled={busy} onClick={() => {
                      setSaved(false)
                      setPreview('')
                      setDraft({ index: i, title: s.title, explanation: s.explanation })
                    }}>
                      <Pencil size={13} /> Edit section
                    </button>
                    <button className="secondary-btn" disabled={busy} onClick={() => generate(i)}>
                      <RefreshCw size={13} /> Regenerate
                    </button>
                  </div>
                </div>
                <h3>{s.title}</h3>
                {s.board && (
                  <figure>
                    <button onClick={() => onSeek(s.board!.time)}>
                      <img
                        loading="lazy"
                        src={slideImageUrl(videoId, s.board.id)}
                        alt={'Board at ' + s.board.timestamp_formatted}
                      />
                    </button>
                    <figcaption>Original board · {s.board.timestamp_formatted}</figcaption>
                    <details>
                      <summary>Board OCR</summary>
                      <p>{s.board.ocr || 'Unclear or OCR unavailable'}</p>
                    </details>
                  </figure>
                )}
                {draft?.index === i ? (
                  <form className="section-editor" onSubmit={(e) => { e.preventDefault(); void saveSection() }}>
                    <label>Section heading
                      <input required maxLength={240} dir="auto" value={draft.title} disabled={!!pending}
                        onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
                    </label>
                    <label>Your explanation
                      <textarea required dir="auto" rows={6} maxLength={12000} value={draft.explanation} disabled={!!pending}
                        onChange={(e) => setDraft({ ...draft, explanation: e.target.value })} />
                    </label>
                    <small>Original boards, timestamps and the revision guide stay unchanged.</small>
                    <div className="section-actions">
                      <button type="submit" className="primary-btn"
                        disabled={!!pending || !draft.title.trim() || !draft.explanation.trim()}>Save section</button>
                      <button type="button" className="secondary-btn" disabled={!!pending}
                        onClick={() => setDraft(null)}>Cancel</button>
                    </div>
                  </form>
                ) : (
                  <>
                    <h4>{s.mode === 'edited' ? 'Personal notes' : s.mode === 'excerpts' ? 'Source excerpts' : 'AI explanation'}</h4>
                    <p dir="auto">{s.explanation}</p>
                  </>
                )}
                <Points title="Definitions" items={s.definitions} />
                <Points title="Formulas · verify against the source" items={s.formulas} />
                <Points title="Examples" items={s.examples} />
                <Points title="Observations" items={s.observations} />
              </article>
            ))}
            <article id="revision">
              <h3>Revision guide</h3>
              <p>{notes.final.summary}</p>
              <Points title="Key takeaways" items={notes.final.takeaways} />
              <Points title="Revision notes" items={notes.final.revision} />
              <Points title="Definitions" items={notes.final.definitions} />
              <Points title="Practice questions" items={notes.final.quiz} />
            </article>
          </div>
        </div>
      )}
    </div>
  )
}
