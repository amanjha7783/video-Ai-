import { useEffect, useRef, useState } from 'react'
import { api } from './lib/api'

type Progress = {
  completed: number
  total: number
  preview: string | { start: number; text: string }[]
}

export function useBatches() {
  const [progress, setProgress] = useState<Progress | null>(null)
  const [paused, setPaused] = useState(false)
  const [running, setRunning] = useState(false)
  const stop = useRef(false)
  useEffect(
    () => () => {
      stop.current = true
    },
    [],
  )

  async function generate(path: string, inputs: Record<string, unknown>) {
    stop.current = false
    setRunning(true)
    setPaused(false)
    try {
      do {
        const { data } = await api.post(path, { ...inputs, incremental: true })
        if (data.done !== false) {
          setProgress(null)
          setPaused(false)
          return data
        }
        setProgress(data)
      } while (!stop.current)
      return null
    } catch (error) {
      setPaused(true)
      throw error
    } finally {
      setRunning(false)
    }
  }

  function pause() {
    stop.current = true
    setPaused(true)
  }
  return {
    generate,
    progress,
    paused,
    pause,
    running,
    clear: () => {
      setProgress(null)
      setPaused(false)
    },
  }
}

export function GenerationProgress({ batches, unit }: { batches: ReturnType<typeof useBatches>; unit: string }) {
  const { progress, pause, paused, running } = batches
  if (!progress && !running) return null
  return (
    <div className="generation-progress">
      <div role="status">
        <b>
          {progress ? (
            <>
              {progress.completed.toLocaleString()} of {progress.total.toLocaleString()} {unit} saved
            </>
          ) : (
            <>Preparing {unit}…</>
          )}
        </b>
        {paused ? (
          <span>{running ? 'Pausing after this batch…' : 'Use the same settings and generate again to resume.'}</span>
        ) : (
          <button className="secondary-btn" onClick={pause}>
            Pause after this batch
          </button>
        )}
      </div>
      <progress aria-label={unit + ' completed'} value={progress?.completed} max={progress?.total} />
      {progress && (
        <div dir="auto">
          {typeof progress.preview === 'string'
            ? progress.preview
            : progress.preview.map((s, i) => <p key={i}>{s.text}</p>)}
        </div>
      )}
    </div>
  )
}
