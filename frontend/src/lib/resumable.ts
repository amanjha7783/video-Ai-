import { Upload } from 'tus-js-client'
import { api } from './api'

type Reservation = {
  upload_id: string
  url: string
  object: string
  bucket: string
  resumable_url: string
  chunk_bytes: number
}

// One owner-scoped reservation per transfer. Avoid persisting signed URLs or
// attaching the API's bearer header to the storage provider.
export async function resumableUpload(file: File, signal: AbortSignal, progress: (loaded: number) => void) {
  const { data } = await api.post<Reservation>('/uploads', { filename: file.name, size_bytes: file.size }, { signal })
  const origin = import.meta.env.VITE_STORAGE_ORIGIN
  const signed = new URL(data.url)
  const token = signed.searchParams.get('token')
  if (signed.protocol !== 'https:' || signed.origin !== origin || !token ||
      data.resumable_url !== origin + '/storage/v1/upload/resumable' || data.chunk_bytes !== 6 * 1024 ** 2) {
    throw new Error('Storage configuration mismatch. Contact your administrator.')
  }
  await new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    const fail = () => reject(new Error('Private transfer interrupted. Please try the upload again.'))
    const upload = new Upload(file, {
      endpoint: data.resumable_url,
      chunkSize: data.chunk_bytes,
      retryDelays: [0, 1000, 3000, 8000],
      storeFingerprintForResuming: false,
      uploadDataDuringCreation: true,
      metadata: { bucketName: data.bucket, objectName: data.object, contentType: file.type || 'application/octet-stream' },
      onBeforeRequest(req) {
        if (new URL(req.getURL()).origin !== origin) throw new Error('Unexpected storage origin.')
        req.setHeader('x-signature', token)
      },
      onProgress: progress,
      onError: () => { signal.removeEventListener('abort', cancel); fail() },
      onSuccess: () => { signal.removeEventListener('abort', cancel); resolve() },
    })
    function cancel() {
      void upload.abort().then(fail, fail)
    }
    signal.addEventListener('abort', cancel, { once: true })
    upload.start()
  })
  return api.post('/uploads/' + encodeURIComponent(data.upload_id) + '/complete', null, { signal })
}
