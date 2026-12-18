import { useLocation } from 'react-router'

/** Shows the current URL, so tests can check that filters reach the URL. */
export function LocationDisplay() {
  const location = useLocation()
  // A plain <div>: <output> would add an extra "status" role to the page.
  return <div data-testid="location">{location.pathname + location.search}</div>
}
