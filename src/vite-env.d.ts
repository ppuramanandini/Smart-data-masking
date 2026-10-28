/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API base path or URL. Default '/api/v1' (same origin; the Vite dev server proxies /api to the backend). */
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
