import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'

import './index.css'
import App from './App.tsx'
import { createQueryClient } from './queryClient'

const queryClient = createQueryClient()

// Providers give every component access to shared things:
// - QueryClientProvider: the data cache (TanStack Query)
// - BrowserRouter: the current URL and navigation (React Router)
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
