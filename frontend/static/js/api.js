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

  window.apiFetch = async (path, options = {}) => {
    const token = localStorage.getItem('guardian_token');
    const headers = new Headers(options.headers || {});
    if (token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`);
    }

    const res = await fetch(window.apiUrl(path), {
      ...options,
      headers,
      credentials: options.credentials || 'include',
    });

    if (res.status === 401 && !String(path).includes('/login') && !String(path).includes('/auth/')) {
      localStorage.removeItem('guardian_token');
      if (!window.location.pathname.includes('/login')) {
        window.location.href = '/login';
      }
    }

    return res;
  };
})();
