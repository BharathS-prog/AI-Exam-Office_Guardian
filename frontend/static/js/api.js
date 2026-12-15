(() => {
  const configuredBase = document.querySelector('meta[name="api-base-url"]')?.content
    || window.VITE_API_URL
    || window.NEXT_PUBLIC_API_URL
    || '';
  const base = configuredBase.replace(/\/+$/, '');

  window.apiUrl = (path) => {
    const value = String(path || '');
    if (/^(?:[a-z][a-z\d+.-]*:)?\/\//i.test(value)) return value;
    return `${base}/${value.replace(/^\/+/, '')}`;
  };

  window.apiFetch = (path, options = {}) => fetch(window.apiUrl(path), {
    ...options,
    credentials: options.credentials || 'include'
  });
})();
