import { defaultUploadGateway } from '../../api/queries/uploads'
import { UploadQueue } from './uploadQueue'

let queue: UploadQueue | undefined

/** Lazy, stable instance shared by the Layout host and Jobs. No gateway call occurs at construction. */
export function getDefaultUploadQueue(): UploadQueue {
  if (!queue) {
    const storage = typeof window === 'undefined' ? undefined : {
      getItem: (key: string) => window.sessionStorage.getItem(key),
      setItem: (key: string, value: string) => window.sessionStorage.setItem(key, value),
    }
    queue = new UploadQueue({ gateway: defaultUploadGateway, storage })
  }
  return queue
}
