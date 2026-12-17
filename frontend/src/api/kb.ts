import { ApiError, authHeaders, request } from './client'

export type KBCategory =
  | 'transfer'
  | 'wealth'
  | 'card'
  | 'subscription'
  | 'bills'
  | 'payment'
  | 'security'
  | 'anti_fraud'
  | 'faq'

export type KBScope = 'all' | 'public' | 'private'
export type KBHitScope = 'public' | 'private'
export type KBReranker = 'heuristic' | 'ollama' | 'openai'

export interface KBDocumentSummary {
  doc_id: string
  title: string
  category: KBCategory | string
  version: string
  effective_date: string
  scope: KBHitScope
  filename?: string | null
  source_format?: string | null
  chunk_count?: number | null
  char_count?: number | null
}

export interface KBChunkItem {
  chunk_id: string
  parent_id?: string | null
  section_title: string
  content: string
  parent_content?: string | null
  chunk_index: number
  char_start?: number | null
  char_end?: number | null
}

export interface KBDocumentDetail {
  document: KBDocumentSummary
  chunks: KBChunkItem[]
}

export interface KBSearchHit {
  doc_id: string
  chunk_id: string
  parent_id?: string | null
  scope: KBHitScope
  title: string
  category: string
  version: string
  effective_date?: string
  section_title: string
  snippet: string
  parent_snippet?: string | null
  score: number
  lex_score?: number
  vec_score?: number
  rrf_score?: number
  rerank_score?: number
}

export interface KBSearchResponse {
  kind: 'kb_search' | string
  query: string
  category: string | null
  retrieval_mode: string
  hit_count: number
  hits: KBSearchHit[]
  disclaimer?: string
  rewritten_query?: string
  rewritten_terms?: string[]
  reranker?: string
  tier_scope?: string
}

export interface KBSearchRequestBody {
  query: string
  category?: KBCategory | null
  top_k?: number
  scope?: KBScope
  reranker?: KBReranker | null
}

const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')

export const kbApi = {
  async listDocuments(
    sid: string,
    params?: { category?: KBCategory | '' | null; scope?: KBScope },
  ): Promise<{ documents: KBDocumentSummary[]; count: number }> {
    const qs = new URLSearchParams()
    if (params?.category) qs.set('category', params.category)
    if (params?.scope) qs.set('scope', params.scope)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    const res = await request<{ data: { documents: KBDocumentSummary[]; count: number } }>(
      `/me/kb/documents${suffix}`,
      sid,
      'GET',
    )
    return res.data
  },

  async getDocument(sid: string, docId: string): Promise<KBDocumentDetail> {
    const res = await request<{ data: KBDocumentDetail }>(
      `/me/kb/documents/${encodeURIComponent(docId)}`,
      sid,
      'GET',
    )
    return res.data
  },

  async uploadUserDocument(sid: string, formData: FormData): Promise<KBDocumentSummary> {
    if (navigator.onLine === false) {
      throw new ApiError('offline_before_submit', '网络已断开，本次上传未发出。')
    }
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 120000)
    let response: Response
    try {
      // Do NOT set Content-Type manually for FormData; browser sets multipart boundary.
      response = await fetch(`${BASE}/me/kb/user-documents`, {
        method: 'POST',
        cache: 'no-store',
        signal: controller.signal,
        headers: { ...authHeaders(sid) },
        body: formData,
      })
    } catch {
      clearTimeout(timer)
      throw new ApiError('network_error', '文档上传连接中断或超时，请刷新列表确认是否已入库。')
    } finally {
      clearTimeout(timer)
    }

    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      throw new ApiError('invalid_response', '服务端响应解析失败，请刷新文档列表确认。', response.status)
    }

    if (!response.ok) {
      const p = payload as {
        code?: string
        message?: string
        detail?: string
        data?: unknown
        error?: { code?: string; message?: string }
      }
      const code = p?.error?.code || p?.code || 'kb_upload_failed'
      const message =
        p?.error?.message ||
        p?.message ||
        (typeof p?.detail === 'string' ? p.detail : '') ||
        '文档上传失败，请检查文件格式与大小后重试。'
      throw new ApiError(code, message, response.status, p?.data ?? null)
    }

    const data = (payload as { data?: { document?: KBDocumentSummary } })?.data
    if (!data?.document) {
      throw new ApiError('invalid_response', '服务端未返回文档元数据。', response.status)
    }
    return data.document
  },

  async deleteUserDocument(sid: string, docId: string): Promise<{ deleted: boolean; doc_id: string }> {
    const res = await request<{ data: { deleted: boolean; doc_id: string } }>(
      `/me/kb/user-documents/${encodeURIComponent(docId)}`,
      sid,
      'DELETE',
    )
    return res.data
  },

  async searchKB(sid: string, body: KBSearchRequestBody): Promise<KBSearchResponse> {
    const res = await request<{ data: KBSearchResponse }>('/me/kb/search', sid, 'POST', body)
    return res.data
  },
}
