/**
 * How relevance scores are shown (OPS-60).
 *
 * A similar incident's ranking `score` is its similarity plus a small bonus
 * when it has a validated resolution, so it can go above 1 ("score 1.03"),
 * which reads as a mistake. We show the similarity as the main number,
 * kept between 0 and 1, and name the bonus separately. The list order still
 * comes from the backend's `score`: we only change the text.
 */

/** A 0–1 score with two decimals; values outside 0–1 are clamped. */
export function formatScore(value: number): string {
  return Math.min(1, Math.max(0, value)).toFixed(2)
}

/** "similarity 0.98 · +0.05 validated resolution" (the bonus part only when one was added). */
export function similarityLabel(similarity: number, boost: number): string {
  const main = `similarity ${formatScore(similarity)}`
  return boost > 0 ? `${main} · +${boost.toFixed(2)} validated resolution` : main
}
