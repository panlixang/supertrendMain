import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import HomePage from './pages/HomePage';
import PatternPage from './pages/PatternPage';
import MarketResearch from './pages/MarketResearch';
import AiLearnPage from './pages/AiLearnPage';
import ComboIndicatorPage from './pages/ComboIndicatorPage';

const KStructurePage = React.lazy(() => import('./pages/kstructure/KStructurePage'));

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
          <Route path="market-research" element={<MarketResearch />} />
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
