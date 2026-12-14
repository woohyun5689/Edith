// Must stay the first import: fills in crypto.randomUUID before any module uses it.
import './lib/polyfills';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { ErrorBoundary } from './components/ErrorBoundary';
import { initApiBase } from './lib/api';
import './index.css';

function applyTheme() {
  try {
    const raw = localStorage.getItem('openjarvis-settings');
    const settings = raw ? JSON.parse(raw) : {};
    const theme = settings.theme || 'system';
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
      document.documentElement.classList.remove('light');
    } else if (theme === 'light') {
      document.documentElement.classList.add('light');
      document.documentElement.classList.remove('dark');
    }
  } catch { /* use system default */ }
}

const path = window.location.pathname.replace(/\/$/, '');
const root = createRoot(document.getElementById('root')!);

if (path === '/desktop-pet') {
  document.documentElement.classList.add('desktop-pet-document');
  void import('./components/Desktop/DesktopPetWindow').then(({ DesktopPetWindow }) => {
    root.render(<StrictMode><DesktopPetWindow /></StrictMode>);
  });
} else if (path === '/desktop-pet-caption') {
  document.documentElement.classList.add('desktop-pet-document');
  void import('./components/Desktop/DesktopPetCaptionWindow').then(({ DesktopPetCaptionWindow }) => {
    root.render(<StrictMode><DesktopPetCaptionWindow /></StrictMode>);
  });
} else {
  applyTheme();
  // Fetch the API base URL from the Tauri backend before rendering.
  // This ensures JARVIS_PORT is defined in one place (the Rust backend).
  // In non-Tauri environments this is a no-op.
  void initApiBase().finally(async () => {
    const mediaWindow = path === '/voice/media';
    const servicesWindow = path === '/voice/services';
    const Page = servicesWindow ? (await import('./components/Voice/ServicesWindow')).ServicesWindowPage
      : mediaWindow ? (await import('./components/Voice/MediaPane')).MediaWindowPage : (await import('./App')).default;
    if (!mediaWindow && !servicesWindow) void import('./lib/analytics').then(({ initAnalytics }) => initAnalytics());

    root.render(
      <StrictMode>
        <ErrorBoundary>
          <BrowserRouter>
            <Page />
          </BrowserRouter>
        </ErrorBoundary>
      </StrictMode>,
    );
  });
}
