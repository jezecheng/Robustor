import { formatDateTime, formatDuration } from '../../utils/time'
import type { TaskFormatters } from './taskView'

/** Fixed GMT+8 formatting, delegated entirely to the shared foundation module. */
export const defaultTaskFormatters: TaskFormatters = {
  dateTime: (timestampMs) => formatDateTime(timestampMs, { seconds: false }),
  duration: formatDuration,
}
