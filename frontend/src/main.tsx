import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './index.css'

const seatRequested = new URLSearchParams(window.location.search).get('workspace') === 'seat'
const SeatWorkspace = React.lazy(() => import('./components/SeatWorkspace').then(module => ({ default: module.SeatWorkspace })))

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {seatRequested
      ? <React.Suspense fallback={<p className="workspace-loading" role="status">正在打开坐席工作台…</p>}><SeatWorkspace /></React.Suspense>
      : <App />}
  </React.StrictMode>,
)
