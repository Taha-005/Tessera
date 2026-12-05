import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

// Same address as the UI by default (Vite forwards /api in development; FastAPI serves both in production).
// Override with VITE_API_BASE_URL in frontend/.env.local (git-ignored).
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? ''

// Typed from the backend's OpenAPI schema (src/api/schema.d.ts, made by `npm run generate:api`).
export const api = createClient<paths>({ baseUrl })

export type Workspace = components['schemas']['Workspace']
export type Rule = components['schemas']['Rule']
export type Course = components['schemas']['Course']

/** Turns FastAPI's error body into one readable sentence. */
export function errorText(error: unknown): string {
  const d = (error as { detail?: unknown })?.detail
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && 'errors' in d) return (d as { errors: string[] }).errors.join('; ')
  if (Array.isArray(d)) return d.map((x: { msg?: string }) => x.msg).join('; ')
  return 'The server did not answer. Is the backend running?'
}
