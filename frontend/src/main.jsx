import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import HomePage from './pages/HomePage';
import PatternPage from './pages/PatternPage';
import MarketResearch from './pages/MarketResearch';
import AiLearnPage from './pages/AiLearnPage';
import ComboIndicatorPage from './pages/ComboIndicatorPage';
import Arbitrage from './pages/Arbitrage';

// Keep the small stylesheet in the entry bundle across lazy route changes.
import './pages/kstructure/structure.css';

const LaoTangPage = React.lazy(() => import('./pages/laotang/LaoTangPage'));
const WaveStructurePage = React.lazy(() => import('./pages/kstructure/WaveStructurePage'));
const KStructurePage = React.lazy(async () => {
  const key = 'k-structure:reload';
  let page;
  try {
    page = await import('./pages/kstructure/KStructurePage');
  } catch (error) {
    // An open tab may still reference an old chunk after a deployment.
    try {
      if (navigator.onLine && !sessionStorage.getItem(key)) {
        sessionStorage.setItem(key, '1');
        window.location.reload();
      }
    } catch { /* Private browsing may block storage. Leave manual retry available. */ }
    throw Object.assign(new Error('K线结构资源加载失败，请检查网络后重新加载页面。'), {
      cause: error, reloadPage: true,
    });
  }
  try { sessionStorage.removeItem(key); } catch { /* Storage unavailable. */ }
  return page;
});

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    {document.body.dataset.v6Only ? (
      <React.Suspense fallback={<div>加载模拟盘…</div>}>
        <KStructurePage standalone />
      </React.Suspense>
    ) : <BrowserRouter>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<HomePage />} />
          <Route path="pattern" element={<PatternPage />} />
          <Route path="arbitrage" element={<Arbitrage />} />
          <Route path="market-research" element={<MarketResearch />} />
          <Route path="lao-tang" element={
            <React.Suspense fallback={<div>加载老唐技术…</div>}>
              <LaoTangPage />
            </React.Suspense>
          } />
          <Route path="wave-structure" element={
            <React.Suspense fallback={<div>加载浪形结构…</div>}>
              <WaveStructurePage />
            </React.Suspense>
          } />
          <Route path="k-structure" element={
            <React.Suspense fallback={<div>加载历史回测…</div>}>
              <KStructurePage />
            </React.Suspense>
          } />
          <Route path="ai-learn" element={<AiLearnPage />} />

          <Route path="combo" element={<ComboIndicatorPage />} />
        </Route>
      </Routes>
    </BrowserRouter>}
  </React.StrictMode>,
);
