import { useEffect, useState } from 'react'
import { api } from './api'

function workspaceUrls(destinations: unknown): URL[] {
  if (!Array.isArray(destinations)) return []
  return destinations.flatMap((destination: unknown) => {
    if (typeof destination !== 'string') return []
    try {
      const url = new URL(destination)
      return url.protocol === 'https:' && url.origin === destination ? [url] : []
    } catch {
      return []
    }
  })
}

export function WorkspaceSwitcher() {
  const [destinations, setDestinations] = useState<URL[]>([])

  useEffect(() => {
    const request = new AbortController()
    void api<{ destinations: unknown }>('/api/workspaces', {
      signal: request.signal,
      cache: 'no-store',
    })
      .then((response) => {
        if (!request.signal.aborted) setDestinations(workspaceUrls(response.destinations))
      })
      .catch(() => {
        if (!request.signal.aborted) setDestinations([])
      })
    return () => request.abort()
  }, [])

  if (!destinations.length) return null
  return (
    <details className="workspace-switcher">
      <summary>Switch workspace</summary>
      <nav aria-label="Factory workspaces">
        <ul>
          {destinations.map((url) => (
            <li key={url.origin}>
              <a href={url.href} referrerPolicy="no-referrer">
                {url.host}
              </a>
            </li>
          ))}
        </ul>
      </nav>
    </details>
  )
}
