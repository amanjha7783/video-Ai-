import { useState } from 'react'
import { Download, LoaderCircle } from 'lucide-react'
import { api } from './lib/api'

export function QuickNotesButton({ videoId, title }: { videoId: string; title: string }) {
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')

  async function download() {
    setWorking(true)
    setError('')
    try {
      const { data } = await api.get('/videos/' + videoId + '/notes/quick.pdf', { responseType: 'blob' })
      const url = URL.createObjectURL(data)
      const link = document.createElement('a')
      link.download =
        (title
          .replace(/[^\p{L}\p{N} _-]/gu, '')
          .trim()
          .slice(0, 80) || 'VideoMind') + '-quick-notes.pdf'
      link.href = url
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e: any) {
      const message =
        e.response?.status === 409
          ? 'Finish transcription or extract slides first.'
          : 'Could not download notes. Please try again.'
      setError(message)
    } finally {
      setWorking(false)
    }
  }

  return (
    <div className="quick-notes-action">
      <button
        className="secondary-btn"
        onClick={download}
        disabled={working}
        title="Selected slides and timed excerpts in the original language"
      >
        {working ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
        {working ? 'Preparing PDF…' : 'Quick notes PDF'}
      </button>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
