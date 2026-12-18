import { useParams } from 'react-router'

/** The :id from the URL as a positive whole number, or null if it isn't one. */
export function useIncidentId(): number | null {
  const { id } = useParams()
  const number = Number(id)
  return Number.isInteger(number) && number > 0 ? number : null
}
