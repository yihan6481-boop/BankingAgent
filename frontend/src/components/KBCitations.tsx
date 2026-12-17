import { useState } from 'react'
import type { KBCitationGroup, KBCitationHit } from '../store/useChat'
import '../styles/citations.css'
import { MobileIcon } from './MobileIcon'

const MODE_LABELS: Record<string, string> = {
  pg_hybrid_rrf: 'PG17 混合检索 (BM25 + 向量 RRF)',
  pg_tsvector: 'PG17 词法检索 (tsvector)',
  pg_vector: 'PG17 向量语义检索',
  memory_hybrid_rrf: '内存混合检索 (BM25 + 向量 RRF)',
  memory_bm25: '内存词法检索 (BM25)',
  memory_lexical: '内存词法检索',
  memory_vector: '内存向量检索',
  lexical: '词法检索',
}

function formatScore(hit: KBCitationHit): string {
  if (typeof hit.rerank_score === 'number' && Number.isFinite(hit.rerank_score)) {
    return `重排 ${hit.rerank_score.toFixed(3)}`
  }
  if (typeof hit.rrf_score === 'number' && Number.isFinite(hit.rrf_score)) {
    return `融合 ${hit.rrf_score.toFixed(4)}`
  }
  return `相关度 ${Number(hit.score || 0).toFixed(3)}`
}

export function KBCitations({ citations }: { citations?: KBCitationGroup[] }) {
  const [open, setOpen] = useState(false)
  const [expandedParents, setExpandedParents] = useState<Record<string, boolean>>({})

  if (!citations?.length) return null

  const allHits = citations.flatMap(g => g.hits)
  if (!allHits.length) return null

  const hasPublic = allHits.some(h => h.scope === 'public')
  const hasPrivate = allHits.some(h => h.scope === 'private')

  const toggleParent = (key: string) => {
    setExpandedParents(prev => ({ ...prev, [key]: !prev[key] }))
  }

  return (
    <section className="kb-citation-card" aria-label="参考依据">
      <button
        type="button"
        className="kb-citation-toggle"
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
      >
        <span className="kb-citation-toggle-left">
          <span className="kb-citation-icon">
            <MobileIcon name="book" size={16} weight="fill" />
          </span>
          <span className="kb-citation-title-wrap">
            <strong>参考依据</strong>
            <small>{allHits[0].title} · {allHits[0].section_title || '正文'}（共 {allHits.length} 条）</small>
          </span>
        </span>
        <span className="kb-citation-toggle-right">
          {hasPublic && <span className="kb-scope-badge kb-scope-public">公开条款</span>}
          {hasPrivate && <span className="kb-scope-badge kb-scope-private">私有文档</span>}
          <span className="kb-toggle-chevron">
            <MobileIcon name={open ? 'caret-up' : 'caret-down'} size={14} />
            <span>{open ? '收起' : '展开'}</span>
          </span>
        </span>
      </button>

      {open && (
        <div className="kb-citation-body">
          {citations.map((group, gIdx) => (
            <div key={`${group.query}-${gIdx}`} className="kb-citation-group">
              <ul className="kb-hit-list">
                {group.hits.map((hit, hIdx) => {
                  const key = `${gIdx}-${hit.chunk_id || hit.doc_id}-${hIdx}`
                  const parentOpen = !!expandedParents[key]
                  return (
                    <li key={key} className="kb-hit-item">
                      <div className="kb-hit-header">
                        <div className="kb-hit-title-row">
                          <span
                            className={`kb-scope-badge ${
                              hit.scope === 'private' ? 'kb-scope-private' : 'kb-scope-public'
                            }`}
                          >
                            {hit.scope === 'private' ? '私有文档' : '公开条款'}
                          </span>
                          <strong className="kb-hit-doc-title">{hit.title}</strong>
                          <span className="kb-hit-version">v{hit.version || '1.0'}</span>
                        </div>
                      </div>

                      <div className="kb-hit-submeta">
                        <span>章节：{hit.section_title || '正文'}</span>
                        {hit.effective_date && <span>生效/创建：{hit.effective_date}</span>}
                      </div>

                      <p className="kb-hit-snippet">{hit.snippet}</p>

                      {hit.parent_snippet && (
                        <div className="kb-parent-box">
                          <button
                            type="button"
                            className="kb-parent-toggle"
                            aria-expanded={parentOpen}
                            onClick={() => toggleParent(key)}
                          >
                            <MobileIcon name={parentOpen ? 'caret-up' : 'caret-down'} size={13} />
                            <span>{parentOpen ? '收起所属章节上下文' : '展开所属章节上下文'}</span>
                          </button>
                          {parentOpen && (
                            <div className="kb-parent-content">{hit.parent_snippet}</div>
                          )}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>

              <details className="kb-technical">
                <summary>检索技术详情</summary>
                <div className="kb-citation-meta">
                  {group.retrieval_mode && (
                    <span className="kb-meta-pill">
                      检索模式：{MODE_LABELS[group.retrieval_mode] || group.retrieval_mode}
                    </span>
                  )}
                  {group.reranker && (
                    <span className="kb-meta-pill">重排器：{group.reranker}</span>
                  )}
                  {group.rewritten_query && (
                    <div className="kb-rewrite-line">
                      <span className="kb-rewrite-label">改写检索词：</span>
                      <code>{group.rewritten_query}</code>
                    </div>
                  )}
                  {!!group.rewritten_terms?.length && (
                    <div className="kb-terms-row">
                      <span className="kb-rewrite-label">扩展词项：</span>
                      {group.rewritten_terms.slice(0, 8).map(term => (
                        <span key={term} className="kb-term-chip">
                          {term}
                        </span>
                      ))}
                    </div>
                  )}
                  {group.hits.map((hit, index) => (
                    <div key={index} className="kb-hit-submeta">
                      <span>第 {index + 1} 条 · {formatScore(hit)}</span>
                      {hit.chunk_id && <span className="kb-chunk-id">{hit.chunk_id}</span>}
                    </div>
                  ))}
                </div>
              </details>
              {group.disclaimer && <p className="kb-citation-disclaimer">{group.disclaimer}</p>}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
