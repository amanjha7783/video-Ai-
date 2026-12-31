import axios from 'axios'

const configuredApi = import.meta.env.VITE_API_URL
// The laptop build serves the application and API from a single origin.
export const API_URL = configuredApi === 'same-origin' ? window.location.origin : (configuredApi || 'http://localhost:8000')
export const api = axios.create({ baseURL: `${API_URL}/api` })

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('videomind_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  if (['post', 'put', 'patch'].includes(config.method || '') || config.responseType === 'blob') {
    config.headers.Prefer = 'respond-async'
  }
  return config
})

const mediaTickets = new Map<string, { token: string; expires: number }>()
export async function prepareMedia(videoId: string) {
  const current = mediaTickets.get(videoId)
  if (!current || current.expires < Date.now() / 1000 + 60) {
    const { data } = await api.post('/videos/' + videoId + '/media-ticket')
    mediaTickets.set(videoId, data)
  }
}
export function clearMedia() {
  mediaTickets.clear()
}

export function mediaUrl(videoId: string) {
  const token = mediaTickets.get(videoId)?.token || ''
  return `${API_URL}/api/videos/${videoId}/media?token=${encodeURIComponent(token)}`
}

export async function downloadExport(videoId: string, kind: string, fmt: string, language = 'original') {
  const response = await api.get(`/videos/${videoId}/export`, {
    params: { kind, fmt, language },
    responseType: 'blob',
  })
  const url = URL.createObjectURL(response.data)
  const a = document.createElement('a')
  a.href = url
  a.download = `videomind-${kind}-${videoId}.${fmt}`
  a.click()
  URL.revokeObjectURL(url)
}

export function slideImageUrl(videoId: string, slideId: number) {
  const token = mediaTickets.get(videoId)?.token || ''
  return `${API_URL}/api/videos/${videoId}/slides/${slideId}/image?token=${encodeURIComponent(token)}`
}

export function slideThumbnailUrl(videoId: string, slideId: number) {
  const token = mediaTickets.get(videoId)?.token || ''
  return `${API_URL}/api/videos/${videoId}/slides/${slideId}/thumbnail?token=${encodeURIComponent(token)}`
}

export async function downloadSlidePdf(videoId: string, title = 'slides') {
  const response = await api.get(`/videos/${videoId}/slides/export.pdf`, {
    responseType: 'blob',
  })
  const url = URL.createObjectURL(response.data)
  const a = document.createElement('a')
  a.href = url
  const cleanTitle = title.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 40) || 'slides'
  a.download = `${cleanTitle}-slides.pdf`
  a.click()
  URL.revokeObjectURL(url)
}

export async function downloadSlideZip(videoId: string, title = 'slides') {
  const response = await api.get(`/videos/${videoId}/slides/export.zip`, {
    responseType: 'blob',
  })
  const url = URL.createObjectURL(response.data)
  const a = document.createElement('a')
  a.href = url
  const cleanTitle = title.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 40) || 'slides'
  a.download = `${cleanTitle}-slides.zip`
  a.click()
  URL.revokeObjectURL(url)
}

api.interceptors.response.use(
  async (response) => {
    if (response.status !== 202 || response.config.url?.startsWith('/tasks/')) return response
    // A queued PDF request uses responseType=blob even for the JSON ticket.
    const ticket = response.data instanceof Blob ? JSON.parse(await response.data.text()) : response.data
    if (!ticket?.task_id) return response
    const taskId = encodeURIComponent(ticket.task_id)
    const owner = response.config.headers.Authorization
    let result = response
    while (result.status === 202) {
      await new Promise((resolve) => window.setTimeout(resolve, 1000))
      if (!owner || `Bearer ${localStorage.getItem('videomind_token')}` !== owner) {
        throw new axios.CanceledError('Session changed.')
      }
      result = await api.get(`/tasks/${taskId}`, {
        signal: response.config.signal, responseType: response.config.responseType,
      })
    }
    return result
  },
  async (error) => {
    if (error.response?.data instanceof Blob) {
      try {
        error.response.data = JSON.parse(await error.response.data.text())
      } catch {
        error.message = 'Unable to download this file.'
      }
    }
    return Promise.reject(error)
  },
)

