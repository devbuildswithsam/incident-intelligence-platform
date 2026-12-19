import type { MetricKind } from '../types/evaluation'

/**
 * An evaluation metric as the reports show it (the same rules as
 * app/ai/evaluation/metrics.py `_fmt`): null is "n/a", not measured.
 */
export function formatMetric(value: number | null | undefined, kind: MetricKind | string): string {
  if (value === null || value === undefined) return 'n/a'
  switch (kind) {
    case 'share':
      return `${Math.round(value * 100)}%`
    case 'ms':
      return `${Math.round(value).toLocaleString('en')} ms`
    case 'usd':
      return `$${value.toFixed(4)}`
    case 'number':
      return value.toLocaleString('en', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    case 'ratio':
      return value.toFixed(2)
    default:
      return value.toLocaleString('en')
  }
}
