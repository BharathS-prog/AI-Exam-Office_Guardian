(() => {
  const isLocal =
    window.location.hostname === 'localhost' ||
    window.location.hostname === '127.0.0.1';

  const base = isLocal ? '' : 'https://ai-exam-office-guardian.onrender.com';

  window.apiUrl = (path) => {
    const value = String(path || '');
    if (/^(?:[a-z][a-z\d+.-]*:)?\/\//i.test(value)) return value;
    const cleanPath = value.replace(/^\/+/, '');
    if (!cleanPath) return base || '/';
    return base ? `${base}/${cleanPath}` : `/${cleanPath}`;
  };

  window.apiFetch = (path, options = {}) =>
    fetch(window.apiUrl(path), {
      ...options,
      credentials: options.credentials || 'include',
    });
})();
