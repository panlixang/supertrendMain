import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import HomePage from './pages/HomePage';
import PatternPage from './pages/PatternPage';
import MarketResearch from './pages/MarketResearch';
import AiLearnPage from './pages/AiLearnPage';
import ComboIndicatorPage from './pages/ComboIndicatorPage';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<HomePage />} />
          <Route path="pattern" element={<PatternPage />} />
          <Route path="market-research" element={<MarketResearch />} />
          <Route path="ai-learn" element={<AiLearnPage />} />

          <Route path="combo" element={<ComboIndicatorPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  </React.StrictMode>,
);
