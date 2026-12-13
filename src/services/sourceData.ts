// Typed client for the imported source datasets (/api/v1/source-datasets, backend Task 09). The server decides which
// datasets the signed-in role may open (existing dataset permission + record scope) and which columns, masked how
// (saved policies, default deny). Values arrive already masked; denied and unclassified columns never arrive.

import { api } from './api'

export interface SourceColumn {
  column: string // the real column name in the imported table
  field: string // the privacy field (lower case) the values are keyed by
  classified: boolean
  allowed: boolean
  strategy: string | null
  sensitivity: string | null
  kind: string | null
  explanation: string
  primary_key: boolean
}

export interface SourceDataset { name: string; label: string; resource: string; primary_key: string[]; columns: SourceColumn[]; visible_columns: number }

export interface SourcePage {
  dataset: string
  label: string
  resource: string
  primary_key: string[]
  columns: SourceColumn[]
  strategies: Record<string, string>
  items: Record<string, unknown>[]
  limit: number
  offset: number
  has_more: boolean
  total: number
}

export interface SourceRecord { dataset: string; label: string; key: string; columns: SourceColumn[]; strategies: Record<string, string>; item: Record<string, unknown> }

const S = '/source-datasets'

export const sourceDataApi = {
  datasets: (signal?: AbortSignal) => api<SourceDataset[]>(S, { signal }),
  page: (name: string, limit: number, offset: number, signal?: AbortSignal) => api<SourcePage>(`${S}/${name}/records`, { query: { limit, offset }, signal }),
  record: (name: string, key: string, signal?: AbortSignal) => api<SourceRecord>(`${S}/${name}/records/${encodeURIComponent(key)}`, { signal }),
}
