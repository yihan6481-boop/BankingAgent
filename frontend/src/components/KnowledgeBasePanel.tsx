import { useCallback, useEffect, useState } from 'react'
import { ApiError, kbApi } from '../api'
import type {
  KBCategory,
  KBDocumentDetail,
  KBDocumentSummary,
  KBReranker,
  KBScope,
  KBSearchResponse,
} from '../api'
import { MobileIcon } from './MobileIcon'

const CATEGORY_LABELS: Record<string, string> = {
  transfer: '转账与限额',
  wealth: '理财产品',
  card: '账户与银行卡',
  subscription: '订阅与代扣',
  bills: '账单与退款',
  payment: '跨境与线上支付',
  security: '安全认证与隐私',
  anti_fraud: '反诈防骗',
  faq: '常见问答与边界',
}

const CATEGORIES: KBCategory[] = [
  'transfer',
  'wealth',
  'card',
  'subscription',
  'bills',
  'payment',
  'security',
  'anti_fraud',
  'faq',
]

const SAMPLE_QUERIES = [
  '手抖输错密码锁卡怎么办',
  '招商招钱宝货币A起购金额是多少',
  '跨行转账手续费和到账时间',
  '一类卡二类卡限额区别',
]

type SubTab = 'browse' | 'private' | 'debugger'

export function KnowledgeBasePanel({ sid }: { sid: string }) {
  const [subTab, setSubTab] = useState<SubTab>('browse')

  // Browse state
  const [scopeFilter, setScopeFilter] = useState<KBScope>('all')
  const [categoryFilter, setCategoryFilter] = useState<KBCategory | ''>('')
  const [docs, setDocs] = useState<KBDocumentSummary[]>([])
  const [docsLoading, setDocsLoading] = useState(false)
  const [docsError, setDocsError] = useState('')

  // Detail inspection state
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null)
  const [docDetail, setDocDetail] = useState<KBDocumentDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [expandedDetailParents, setExpandedDetailParents] = useState<Record<string, boolean>>({})

  // Private upload & delete state
  const [privateDocs, setPrivateDocs] = useState<KBDocumentSummary[]>([])
  const [privateLoading, setPrivateLoading] = useState(false)
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadTitle, setUploadTitle] = useState('')
  const [uploadCategory, setUploadCategory] = useState<KBCategory>('faq')
  const [uploadVersion, setUploadVersion] = useState('1.0')
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [uploadSuccess, setUploadSuccess] = useState('')
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [privateActionError, setPrivateActionError] = useState('')

  // Debugger state
  const [debugQuery, setDebugQuery] = useState('')
  const [debugScope, setDebugScope] = useState<KBScope>('all')
  const [debugReranker, setDebugReranker] = useState<KBReranker>('heuristic')
  const [debugCategory, setDebugCategory] = useState<KBCategory | ''>('')
  const [debugTopK, setDebugTopK] = useState<number>(4)
  const [debugLoading, setDebugLoading] = useState(false)
  const [debugError, setDebugError] = useState('')
  const [debugResult, setDebugResult] = useState<KBSearchResponse | null>(null)
  const [expandedHitParents, setExpandedHitParents] = useState<Record<string, boolean>>({})

  const loadDocuments = useCallback(async () => {
    setDocsLoading(true)
    setDocsError('')
    try {
      const res = await kbApi.listDocuments(sid, {
        category: categoryFilter || undefined,
        scope: scopeFilter,
      })
      setDocs(res.documents || [])
    } catch (e) {
      setDocsError(e instanceof Error ? e.message : '知识库文档列表加载失败，请重试。')
    } finally {
      setDocsLoading(false)
    }
  }, [sid, categoryFilter, scopeFilter])

  const loadPrivateDocuments = useCallback(async () => {
    setPrivateLoading(true)
    setPrivateActionError('')
    try {
      const res = await kbApi.listDocuments(sid, { scope: 'private' })
      setPrivateDocs(res.documents || [])
    } catch (e) {
      setPrivateActionError(e instanceof Error ? e.message : '私有文档加载失败。')
    } finally {
      setPrivateLoading(false)
    }
  }, [sid])

  useEffect(() => {
    void loadDocuments()
  }, [loadDocuments])

  useEffect(() => {
    void loadPrivateDocuments()
  }, [loadPrivateDocuments])

  const openDocument = async (docId: string) => {
    setSelectedDocId(docId)
    setDetailLoading(true)
    setDetailError('')
    setExpandedDetailParents({})
    try {
      const detail = await kbApi.getDocument(sid, docId)
      setDocDetail(detail)
    } catch (e) {
      setDocDetail(null)
      setDetailError(e instanceof Error ? e.message : '文档切片详情读取失败。')
    } finally {
      setDetailLoading(false)
    }
  }

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!uploadFile) {
      setUploadError('请先选择要上传的 .md、.txt 或 .pdf 文档。')
      return
    }
    setUploading(true)
    setUploadError('')
    setUploadSuccess('')
    try {
      const formData = new FormData()
      formData.append('file', uploadFile)
      if (uploadTitle.trim()) formData.append('title', uploadTitle.trim())
      formData.append('category', uploadCategory)
      if (uploadVersion.trim()) formData.append('version', uploadVersion.trim())

      const created = await kbApi.uploadUserDocument(sid, formData)
      setUploadSuccess(
        `已成功导入私有文档「${created.title}」（${created.chunk_count ?? 0} 个切片，租户隔离保护）。`,
      )
      setUploadFile(null)
      setUploadTitle('')
      const input = document.getElementById('kb-private-file-input') as HTMLInputElement | null
      if (input) input.value = ''
      await Promise.all([loadPrivateDocuments(), loadDocuments()])
    } catch (err) {
      if (err instanceof ApiError && err.status === 503) {
        setUploadError('当前服务未连接 PostgreSQL 私有知识库存储，暂不支持上传。')
      } else {
        setUploadError(err instanceof Error ? err.message : '文档上传失败，请重试。')
      }
    } finally {
      setUploading(false)
    }
  }

  const handleDeletePrivate = async (docId: string) => {
    setDeletingId(docId)
    setPrivateActionError('')
    try {
      await kbApi.deleteUserDocument(sid, docId)
      setConfirmDeleteId(null)
      if (selectedDocId === docId) {
        setSelectedDocId(null)
        setDocDetail(null)
      }
      await Promise.all([loadPrivateDocuments(), loadDocuments()])
    } catch (err) {
      setPrivateActionError(err instanceof Error ? err.message : '删除失败，请重试。')
    } finally {
      setDeletingId(null)
    }
  }

  const runDebugSearch = async (queryText?: string) => {
    const q = (queryText ?? debugQuery).trim()
    if (!q) {
      setDebugError('请输入检索测试问题。')
      return
    }
    if (queryText !== undefined) setDebugQuery(queryText)
    setDebugLoading(true)
    setDebugError('')
    setExpandedHitParents({})
    try {
      const res = await kbApi.searchKB(sid, {
        query: q,
        scope: debugScope,
        reranker: debugReranker,
        category: debugCategory || null,
        top_k: debugTopK,
      })
      setDebugResult(res)
    } catch (err) {
      setDebugError(err instanceof Error ? err.message : '检索请求失败，请检查服务状态。')
    } finally {
      setDebugLoading(false)
    }
  }

  return (
    <section className="mobile-page kb-page" aria-label="银行知识库与检索调试">
      <div className="kb-page-header">
        <div>
          <div className="eyebrow">KNOWLEDGE BASE · RAG V2</div>
          <h1 className="mobile-heading">知识库与文档中心</h1>
          <p className="muted-copy">
            浏览演示银行公开规则条款、管理租户隔离的私有参考文档，并调试混合检索与重排效果。
          </p>
        </div>
      </div>

      <div className="kb-subtabs" role="tablist" aria-label="知识库功能分区">
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'browse'}
          className={`kb-subtab-btn ${subTab === 'browse' ? 'active' : ''}`}
          onClick={() => setSubTab('browse')}
        >
          <MobileIcon name="book" size={16} />
          <span>公开与私有浏览</span>
          <span className="kb-subtab-count">{docs.length}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'private'}
          className={`kb-subtab-btn ${subTab === 'private' ? 'active' : ''}`}
          onClick={() => setSubTab('private')}
        >
          <MobileIcon name="upload" size={16} />
          <span>我的私有文档</span>
          <span className="kb-subtab-count">{privateDocs.length}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'debugger'}
          className={`kb-subtab-btn ${subTab === 'debugger' ? 'active' : ''}`}
          onClick={() => setSubTab('debugger')}
        >
          <MobileIcon name="search" size={16} />
          <span>检索调试器</span>
        </button>
      </div>

      {subTab === 'browse' && (
        <div className="kb-section-stack">
          <div className="kb-toolbar-card">
            <div className="kb-filter-group">
              <label>
                <span>可见范围</span>
                <select
                  className="field"
                  aria-label="可见范围筛选"
                  value={scopeFilter}
                  onChange={e => setScopeFilter(e.target.value as KBScope)}
                >
                  <option value="all">全部（公开 + 我的私有）</option>
                  <option value="public">仅公开银行条款</option>
                  <option value="private">仅我的私有文档</option>
                </select>
              </label>
              <label>
                <span>业务分类</span>
                <select
                  className="field"
                  aria-label="业务分类筛选"
                  value={categoryFilter}
                  onChange={e => setCategoryFilter(e.target.value as KBCategory | '')}
                >
                  <option value="">全部分类</option>
                  {CATEGORIES.map(c => (
                    <option key={c} value={c}>
                      {CATEGORY_LABELS[c] || c}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <button
              type="button"
              className="secondary"
              disabled={docsLoading}
              aria-busy={docsLoading}
              onClick={() => void loadDocuments()}
            >
              <MobileIcon name="refresh" size={15} />
              <span>刷新列表</span>
            </button>
          </div>

          {docsError && (
            <div className="mobile-error" role="alert">
              <span>{docsError}</span>
              <button type="button" onClick={() => void loadDocuments()}>
                重试
              </button>
            </div>
          )}

          <div className="kb-browse-layout">
            <div className="kb-doc-list-panel">
              {docsLoading && !docs.length ? (
                <p className="muted-copy">正在加载知识库文档…</p>
              ) : !docs.length ? (
                <div className="kb-empty-card">
                  <p className="empty-copy">当前筛选条件下暂无文档。</p>
                </div>
              ) : (
                <ul className="kb-doc-list">
                  {docs.map(doc => {
                    const active = selectedDocId === doc.doc_id
                    return (
                      <li key={doc.doc_id}>
                        <button
                          type="button"
                          className={`kb-doc-card ${active ? 'selected' : ''}`}
                          onClick={() => void openDocument(doc.doc_id)}
                        >
                          <div className="kb-doc-card-top">
                            <span
                              className={`kb-scope-badge ${
                                doc.scope === 'private' ? 'kb-scope-private' : 'kb-scope-public'
                              }`}
                            >
                              {doc.scope === 'private' ? '私有文档' : '公开条款'}
                            </span>
                            <span className="kb-category-tag">
                              {CATEGORY_LABELS[doc.category] || doc.category}
                            </span>
                          </div>
                          <strong className="kb-doc-title">{doc.title}</strong>
                          <div className="kb-doc-meta">
                            <span>版本 v{doc.version}</span>
                            {doc.effective_date && <span>{doc.effective_date}</span>}
                            {typeof doc.chunk_count === 'number' && <span>{doc.chunk_count} 切片</span>}
                          </div>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            <div className="kb-detail-panel">
              {!selectedDocId ? (
                <div className="kb-empty-card">
                  <MobileIcon name="book" size={28} />
                  <strong>选择一篇文档查看章节与父子切片</strong>
                  <p className="muted-copy">点击左侧任意公开条款或私有文档，即可核对分段与正文内容。</p>
                </div>
              ) : detailLoading ? (
                <div className="kb-empty-card">
                  <p className="muted-copy">正在读取文档切片内容…</p>
                </div>
              ) : detailError ? (
                <div className="mobile-error" role="alert">
                  <span>{detailError}</span>
                  <button type="button" onClick={() => void openDocument(selectedDocId)}>
                    重试
                  </button>
                </div>
              ) : docDetail ? (
                <div className="kb-detail-card">
                  <div className="kb-detail-head">
                    <div>
                      <div className="kb-doc-card-top">
                        <span
                          className={`kb-scope-badge ${
                            docDetail.document.scope === 'private' ? 'kb-scope-private' : 'kb-scope-public'
                          }`}
                        >
                          {docDetail.document.scope === 'private' ? '私有文档' : '公开条款'}
                        </span>
                        <span className="kb-category-tag">
                          {CATEGORY_LABELS[docDetail.document.category] || docDetail.document.category}
                        </span>
                        <span className="kb-hit-version">v{docDetail.document.version}</span>
                      </div>
                      <h2>{docDetail.document.title}</h2>
                      <p className="muted-copy">
                        文档标识：{docDetail.document.doc_id} · 共 {docDetail.chunks.length} 个子切片
                        {docDetail.document.effective_date ? ` · 日期 ${docDetail.document.effective_date}` : ''}
                      </p>
                    </div>
                  </div>

                  <ul className="kb-chunk-list">
                    {docDetail.chunks.map((chunk, idx) => {
                      const pOpen = !!expandedDetailParents[chunk.chunk_id]
                      const chunkNo = chunk.chunk_index >= 1 ? chunk.chunk_index : idx + 1
                      return (
                        <li key={chunk.chunk_id} className="kb-chunk-item">
                          <div className="kb-chunk-head">
                            <strong>
                              #{chunkNo} · {chunk.section_title || '正文'}
                            </strong>
                            <span className="kb-chunk-id">{chunk.chunk_id}</span>
                          </div>
                          <p className="kb-chunk-text">{chunk.content}</p>
                          {chunk.parent_content && chunk.parent_content !== chunk.content && (
                            <div className="kb-parent-box">
                              <button
                                type="button"
                                className="kb-parent-toggle"
                                aria-expanded={pOpen}
                                onClick={() =>
                                  setExpandedDetailParents(prev => ({
                                    ...prev,
                                    [chunk.chunk_id]: !prev[chunk.chunk_id],
                                  }))
                                }
                              >
                                <MobileIcon name={pOpen ? 'caret-up' : 'caret-down'} size={13} />
                                <span>{pOpen ? '收起父章节原文' : '查看父章节完整上下文'}</span>
                              </button>
                              {pOpen && <div className="kb-parent-content">{chunk.parent_content}</div>}
                            </div>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}

      {subTab === 'private' && (
        <div className="kb-section-stack">
          <form className="kb-upload-card" onSubmit={e => void handleUpload(e)}>
            <div className="kb-card-heading">
              <h2>上传个人参考文档</h2>
              <span className="kb-scope-badge kb-scope-private">PG17 RLS 租户隔离</span>
            </div>
            <p className="muted-copy">
              支持 <code>.md</code>、<code>.txt</code>、<code>.pdf</code>（最大 5 MiB）。文档仅在当前登录账户下可见并参与检索，可随时彻底级联删除。
            </p>

            {uploadError && (
              <div className="mobile-error" role="alert">
                <span>{uploadError}</span>
                <button type="button" onClick={() => setUploadError('')}>
                  关闭
                </button>
              </div>
            )}
            {uploadSuccess && (
              <div className="kb-success-banner" role="status">
                <MobileIcon name="check-circle" size={16} weight="fill" />
                <span>{uploadSuccess}</span>
              </div>
            )}

            <div className="kb-upload-grid">
              <label className="kb-file-picker-label">
                <span>选择文件（.md / .txt / .pdf）</span>
                <input
                  id="kb-private-file-input"
                  type="file"
                  accept=".md,.txt,.pdf,text/markdown,text/plain,application/pdf"
                  className="field"
                  disabled={uploading}
                  onChange={e => {
                    const f = e.target.files?.[0] || null
                    setUploadFile(f)
                    setUploadError('')
                    setUploadSuccess('')
                  }}
                />
                {uploadFile && (
                  <small className="muted-copy">
                    已选：{uploadFile.name}（{(uploadFile.size / 1024).toFixed(1)} KB）
                  </small>
                )}
              </label>

              <label>
                <span>文档标题（可选，默认取文件名）</span>
                <input
                  type="text"
                  className="field"
                  maxLength={120}
                  placeholder="例如：深圳房屋租赁补充协议"
                  value={uploadTitle}
                  disabled={uploading}
                  onChange={e => setUploadTitle(e.target.value)}
                />
              </label>

              <label>
                <span>业务分类</span>
                <select
                  className="field"
                  value={uploadCategory}
                  disabled={uploading}
                  onChange={e => setUploadCategory(e.target.value as KBCategory)}
                >
                  {CATEGORIES.map(c => (
                    <option key={c} value={c}>
                      {CATEGORY_LABELS[c] || c}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                <span>版本号</span>
                <input
                  type="text"
                  className="field"
                  maxLength={24}
                  placeholder="1.0"
                  value={uploadVersion}
                  disabled={uploading}
                  onChange={e => setUploadVersion(e.target.value)}
                />
              </label>
            </div>

            <div className="kb-upload-actions">
              <button
                type="submit"
                className="primary"
                disabled={uploading || !uploadFile}
                aria-busy={uploading}
              >
                <MobileIcon name="upload" size={16} />
                <span>{uploading ? '正在切片并向量化入库…' : '上传并建立私有索引'}</span>
              </button>
            </div>
          </form>

          <div className="kb-private-list-card">
            <div className="kb-card-heading">
              <h2>我的私有文档列表（{privateDocs.length}）</h2>
              <button
                type="button"
                className="secondary"
                disabled={privateLoading}
                onClick={() => void loadPrivateDocuments()}
              >
                <MobileIcon name="refresh" size={14} />
                <span>刷新</span>
              </button>
            </div>

            {privateActionError && (
              <div className="mobile-error" role="alert">
                <span>{privateActionError}</span>
                <button type="button" onClick={() => setPrivateActionError('')}>
                  关闭
                </button>
              </div>
            )}

            {privateLoading && !privateDocs.length ? (
              <p className="muted-copy">正在加载我的私有文档…</p>
            ) : !privateDocs.length ? (
              <p className="empty-copy">你尚未上传私有参考文档。上传后可在此管理或通过检索调试器测试召回。</p>
            ) : (
              <ul className="kb-private-list">
                {privateDocs.map(doc => (
                  <li key={doc.doc_id} className="kb-private-item">
                    <div className="kb-private-info">
                      <div className="kb-doc-card-top">
                        <span className="kb-scope-badge kb-scope-private">私有文档</span>
                        <span className="kb-category-tag">
                          {CATEGORY_LABELS[doc.category] || doc.category}
                        </span>
                        {doc.source_format && (
                          <span className="kb-format-badge">{doc.source_format.toUpperCase()}</span>
                        )}
                      </div>
                      <strong>{doc.title}</strong>
                      <div className="kb-doc-meta">
                        {doc.filename && <span>原文件：{doc.filename}</span>}
                        <span>切片数：{doc.chunk_count ?? '-'}</span>
                        {typeof doc.char_count === 'number' && <span>字数：{doc.char_count}</span>}
                        {doc.effective_date && <span>导入日期：{doc.effective_date}</span>}
                      </div>
                    </div>

                    <div className="kb-private-actions">
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => {
                          setSubTab('browse')
                          setScopeFilter('all')
                          void openDocument(doc.doc_id)
                        }}
                      >
                        <MobileIcon name="file-text" size={15} />
                        <span>查看切片</span>
                      </button>

                      {confirmDeleteId === doc.doc_id ? (
                        <div className="kb-delete-confirm">
                          <button
                            type="button"
                            className="danger-btn"
                            disabled={deletingId === doc.doc_id}
                            aria-busy={deletingId === doc.doc_id}
                            onClick={() => void handleDeletePrivate(doc.doc_id)}
                          >
                            {deletingId === doc.doc_id ? '删除中…' : '确认删除'}
                          </button>
                          <button
                            type="button"
                            className="secondary"
                            disabled={deletingId === doc.doc_id}
                            onClick={() => setConfirmDeleteId(null)}
                          >
                            取消
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          className="danger-btn"
                          onClick={() => setConfirmDeleteId(doc.doc_id)}
                        >
                          <MobileIcon name="trash" size={15} />
                          <span>删除</span>
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {subTab === 'debugger' && (
        <div className="kb-section-stack">
          <form
            className="kb-debugger-form"
            onSubmit={e => {
              e.preventDefault()
              void runDebugSearch()
            }}
          >
            <div className="kb-card-heading">
              <h2>混合检索调试器 (Hybrid RAG V2)</h2>
              <span className="kb-meta-pill">tsvector + 向量余弦 + RRF + 重排</span>
            </div>

            <div className="kb-debugger-query-row">
              <input
                type="text"
                className="field"
                aria-label="调试检索问题"
                maxLength={200}
                placeholder="输入口语或专业金融问题，例如：手抖输错密码锁卡怎么办"
                value={debugQuery}
                onChange={e => setDebugQuery(e.target.value)}
              />
              <button
                type="submit"
                className="primary"
                disabled={debugLoading || !debugQuery.trim()}
                aria-busy={debugLoading}
              >
                <MobileIcon name="search" size={16} />
                <span>{debugLoading ? '检索中…' : '执行检索'}</span>
              </button>
            </div>

            <div className="kb-sample-queries">
              <span className="muted-copy">示例测试：</span>
              {SAMPLE_QUERIES.map(sample => (
                <button
                  key={sample}
                  type="button"
                  className="kb-sample-chip"
                  disabled={debugLoading}
                  onClick={() => void runDebugSearch(sample)}
                >
                  {sample}
                </button>
              ))}
            </div>

            <div className="kb-debugger-controls">
              <label>
                <span>检索范围 (scope)</span>
                <select
                  className="field"
                  value={debugScope}
                  onChange={e => setDebugScope(e.target.value as KBScope)}
                >
                  <option value="all">all（公开 + 我的私有）</option>
                  <option value="public">public（仅公开条款）</option>
                  <option value="private">private（仅私有文档）</option>
                </select>
              </label>
              <label>
                <span>重排策略 (reranker)</span>
                <select
                  className="field"
                  value={debugReranker}
                  onChange={e => setDebugReranker(e.target.value as KBReranker)}
                >
                  <option value="heuristic">heuristic（本地启发式重排）</option>
                  <option value="ollama">ollama（本地 qwen3.5:9b）</option>
                  <option value="openai">openai（远程兼容重排）</option>
                </select>
              </label>
              <label>
                <span>领域限定 (category)</span>
                <select
                  className="field"
                  value={debugCategory}
                  onChange={e => setDebugCategory(e.target.value as KBCategory | '')}
                >
                  <option value="">不限分类</option>
                  {CATEGORIES.map(c => (
                    <option key={c} value={c}>
                      {CATEGORY_LABELS[c] || c}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>返回条数 (top_k)</span>
                <select
                  className="field"
                  value={debugTopK}
                  onChange={e => setDebugTopK(Number(e.target.value))}
                >
                  {[1, 2, 3, 4, 5, 6].map(k => (
                    <option key={k} value={k}>
                      {k} 条
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </form>

          {debugError && (
            <div className="mobile-error" role="alert">
              <span>{debugError}</span>
              <button type="button" onClick={() => setDebugError('')}>
                关闭
              </button>
            </div>
          )}

          {debugResult && (
            <div className="kb-debugger-results">
              <div className="kb-debug-telemetry">
                <span className="kb-meta-pill">
                  <strong>retrieval_mode:</strong> {debugResult.retrieval_mode}
                </span>
                <span className="kb-meta-pill">
                  <strong>reranker:</strong> {debugResult.reranker || '-'}
                </span>
                <span className="kb-meta-pill">
                  <strong>tier_scope:</strong> {debugResult.tier_scope || debugScope}
                </span>
                <span className="kb-meta-pill">
                  <strong>命中:</strong> {debugResult.hit_count} 条
                </span>
              </div>

              {(debugResult.rewritten_query || debugResult.rewritten_terms?.length) && (
                <div className="kb-rewrite-panel">
                  {debugResult.rewritten_query && (
                    <div className="kb-rewrite-line">
                      <span className="kb-rewrite-label">rewritten_query：</span>
                      <code>{debugResult.rewritten_query}</code>
                    </div>
                  )}
                  {!!debugResult.rewritten_terms?.length && (
                    <div className="kb-terms-row">
                      <span className="kb-rewrite-label">rewritten_terms：</span>
                      {debugResult.rewritten_terms.map(term => (
                        <span key={term} className="kb-term-chip">
                          {term}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {!debugResult.hits.length ? (
                <div className="kb-empty-card">
                  <p className="empty-copy">未检索到满足相关度阈值的知识库条款（已触发域外拒答保护）。</p>
                </div>
              ) : (
                <ul className="kb-hit-list">
                  {debugResult.hits.map((hit, idx) => {
                    const key = `${hit.chunk_id}-${idx}`
                    const pOpen = !!expandedHitParents[key]
                    return (
                      <li key={key} className="kb-hit-item">
                        <div className="kb-hit-header">
                          <div className="kb-hit-title-row">
                            <span className="kb-rank-badge">#{idx + 1}</span>
                            <span
                              className={`kb-scope-badge ${
                                hit.scope === 'private' ? 'kb-scope-private' : 'kb-scope-public'
                              }`}
                            >
                              {hit.scope === 'private' ? '私有文档' : '公开条款'}
                            </span>
                            <strong className="kb-hit-doc-title">{hit.title}</strong>
                            <span className="kb-hit-version">v{hit.version}</span>
                          </div>
                          <span className="kb-hit-score">score {hit.score.toFixed(4)}</span>
                        </div>

                        <div className="kb-hit-submeta">
                          <span>章节：{hit.section_title || '正文'}</span>
                          <span>分类：{CATEGORY_LABELS[hit.category] || hit.category}</span>
                          <span className="kb-chunk-id">{hit.chunk_id}</span>
                        </div>

                        <div className="kb-score-breakdown">
                          <span>lex_score: {typeof hit.lex_score === 'number' ? hit.lex_score.toFixed(4) : '-'}</span>
                          <span>vec_score: {typeof hit.vec_score === 'number' ? hit.vec_score.toFixed(4) : '-'}</span>
                          <span>rrf_score: {typeof hit.rrf_score === 'number' ? hit.rrf_score.toFixed(4) : '-'}</span>
                          <span>
                            rerank_score: {typeof hit.rerank_score === 'number' ? hit.rerank_score.toFixed(4) : '-'}
                          </span>
                        </div>

                        <p className="kb-hit-snippet">{hit.snippet}</p>

                        {hit.parent_snippet && (
                          <div className="kb-parent-box">
                            <button
                              type="button"
                              className="kb-parent-toggle"
                              aria-expanded={pOpen}
                              onClick={() =>
                                setExpandedHitParents(prev => ({ ...prev, [key]: !prev[key] }))
                              }
                            >
                              <MobileIcon name={pOpen ? 'caret-up' : 'caret-down'} size={13} />
                              <span>{pOpen ? '收起父章节上下文' : '展开父章节上下文 (parent_snippet)'}</span>
                            </button>
                            {pOpen && <div className="kb-parent-content">{hit.parent_snippet}</div>}
                          </div>
                        )}
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
