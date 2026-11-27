import axios from 'axios';

const defaultHost = typeof window !== 'undefined' && window.location.hostname ? window.location.hostname : '127.0.0.1';
const isHttps = typeof window !== 'undefined' && window.location.protocol === 'https:';
const isViteDev = typeof window !== 'undefined' && window.location.port === '5173';

export const API_BASE_URL = import.meta.env.VITE_API_URL || (
    !isViteDev && typeof window !== 'undefined' && window.location.origin
        ? window.location.origin
        : `${isHttps ? 'https' : 'http'}://${defaultHost}:8000`
);
export const WS_BASE_URL = API_BASE_URL.replace(/^http/, 'ws');

export const getMediaUrl = (path) => {
    if (!path) return '';
    if (path.startsWith('http://') || path.startsWith('https://')) return path;
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    return `${API_BASE_URL}${normalizedPath}`;
};

const api = axios.create({
    baseURL: API_BASE_URL,
    timeout: 10000,
    headers: {
        'Content-Type': 'application/json',
    }
});

api.interceptors.request.use(
    (config) => {
        const token = localStorage.getItem('kudow_token');
        if (token) {
            config.headers.Authorization = `Bearer ${token}`;
        }
        return config;
    },
    (error) => {
        return Promise.reject(error);
    }
);

let refreshInFlight = null;

api.interceptors.response.use(
    (response) => response,
    async (error) => {
        const originalRequest = error.config;
        const reqUrl = originalRequest?.url || '';
        const skipAuthPaths = ['/auth/login', '/auth/refresh', '/auth/register', '/auth/reset-password', '/auth/forgot-password'];
        const shouldSkip = skipAuthPaths.some((p) => reqUrl.includes(p));

        if (error.response?.status === 401 && originalRequest && !originalRequest._retry && !shouldSkip) {
            const refreshToken = localStorage.getItem('kudow_refresh_token');
            if (!refreshToken) {
                localStorage.removeItem('kudow_token');
                if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
                    window.location.assign('/login');
                }
                return Promise.reject(error);
            }

            originalRequest._retry = true;
            try {
                if (!refreshInFlight) {
                    refreshInFlight = axios.post(`${API_BASE_URL}/auth/refresh`, {
                        refresh_token: refreshToken
                    }).finally(() => {
                        refreshInFlight = null;
                    });
                }
                const resRefresh = await refreshInFlight;
                const { access_token, refresh_token: newRefresh } = resRefresh.data || {};
                if (access_token) {
                    localStorage.setItem('kudow_token', access_token);
                    if (newRefresh) {
                        localStorage.setItem('kudow_refresh_token', newRefresh);
                    }
                    originalRequest.headers = originalRequest.headers || {};
                    originalRequest.headers.Authorization = `Bearer ${access_token}`;
                    return api(originalRequest);
                }
            } catch {
                localStorage.removeItem('kudow_token');
                localStorage.removeItem('kudow_refresh_token');
                if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
                    window.location.assign('/login');
                }
            }
        }
        return Promise.reject(error);
    }
);

export default api;
