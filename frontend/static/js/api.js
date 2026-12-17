(() => {
  const DEFAULT_RENDER_BACKEND = 'https://ai-exam-office-guardian.onrender.com';

  const isLocalHost =
    window.location.hostname === 'localhost' ||
    window.location.hostname === '127.0.0.1';

  const configuredBase = (
    document.querySelector('meta[name="api-base-url"]')?.content ||
    window.VITE_API_URL ||
    window.NEXT_PUBLIC_API_URL ||
    window.GUARDIAN_API_URL ||
    (isLocalHost ? '' : DEFAULT_RENDER_BACKEND)
  ).trim();

  const base = configuredBase.replace(/\/+$/, '');

  window.apiUrl = (path) => {
    const value = String(path || '');
    if (/^(?:[a-z][a-z\d+.-]*:)?\/\//i.test(value)) return value;
    const cleanPath = value.replace(/^\/+/, '');
    if (!base) return cleanPath ? `/${cleanPath}` : '/';
    return cleanPath ? `${base}/${cleanPath}` : base;
  };

  window.apiFetch = (path, options = {}) =>
    fetch(window.apiUrl(path), {
      ...options,
      credentials: options.credentials || 'include',
    });
})();