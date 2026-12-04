const API_BASE_URL = import.meta.env.DEV
    ? (import.meta.env.VITE_API_URL || 'http://localhost:8000/api')
    : '/api';

const LAST_REFRESH_KEY = 'cloudStorage_lastRefresh';

/**
 * Enhanced fetch wrapper using HttpOnly cookies exclusively:
 * 1. credentials: 'include' sends HttpOnly access & refresh cookies automatically across tabs
 * 2. Multi-tab safe refresh lock (navigator.locks) prevents parallel refresh-token collisions
 * 3. Transparently retries the original request on 401 after refreshing
 */
let isRefreshing = false;
let failedQueue = [];

const processQueue = (error) => {
    failedQueue.forEach(prom => {
        if (error) {
            prom.reject(error);
        } else {
            prom.resolve();
        }
    });
    failedQueue = [];
};

async function runWithRefreshLock(task) {
    if (typeof navigator !== 'undefined' && navigator.locks && typeof navigator.locks.request === 'function') {
        return navigator.locks.request('cloudstore_auth_refresh', task);
    }
    return task();
}

export async function refreshSessionAPI() {
    return runWithRefreshLock(async () => {
        const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
        });
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.detail || 'Session refresh failed');
        }
        try {
            localStorage.setItem(LAST_REFRESH_KEY, String(Date.now()));
        } catch {
            // Ignore storage quota issues
        }
        return await response.json();
    });
}

async function performSingleRefresh(hadSessionHint) {
    return runWithRefreshLock(async () => {
        // If another tab refreshed the HttpOnly cookie within the last 4 seconds, reuse it
        const lastRefresh = Number(localStorage.getItem(LAST_REFRESH_KEY) || '0');
        if (Date.now() - lastRefresh < 4000) {
            return true;
        }

        const refreshRes = await fetch(`${API_BASE_URL}/auth/refresh`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
        });

        if (refreshRes.ok) {
            localStorage.setItem(LAST_REFRESH_KEY, String(Date.now()));
            return true;
        }

        localStorage.removeItem('cloudStorage_user');
        if (hadSessionHint) {
            window.dispatchEvent(new CustomEvent('auth:session-expired', { detail: { reason: 'expired' } }));
        }
        return false;
    });
}

export async function secureFetch(url, options = {}, isRetry = false) {
    const config = {
        ...options,
        credentials: 'include',
        headers: {
            ...(options.headers || {})
        }
    };

    if (!url.includes('/auth/')) {
        window.dispatchEvent(new Event('auth:activity'));
    }

    const response = await fetch(url, config);

    // If 401 Unauthorized and not already retrying, attempt transparent token refresh
    const isAuthMutation = url.includes('/auth/login') || url.includes('/auth/refresh') || url.includes('/auth/signup') || url.includes('/auth/logout');
    if (response.status === 401 && !isRetry && !isAuthMutation) {
        const hadSessionHint = Boolean(localStorage.getItem('cloudStorage_user')) || !url.includes('/auth/me');

        if (isRefreshing) {
            return new Promise((resolve, reject) => {
                failedQueue.push({ resolve, reject });
            }).then(() => secureFetch(url, options, true));
        }

        isRefreshing = true;
        try {
            const refreshed = await performSingleRefresh(hadSessionHint);
            if (refreshed) {
                processQueue(null);
                return secureFetch(url, options, true);
            }
            processQueue(new Error('Session expired'));
        } catch (err) {
            processQueue(err);
        } finally {
            isRefreshing = false;
        }
    }

    return response;
}

/**
 * Fetches current authenticated user via HttpOnly cookie session.
 */
export async function getMeAPI() {
    const response = await secureFetch(`${API_BASE_URL}/auth/me`, {
        method: 'GET'
    });
    if (!response.ok) {
        return null;
    }
    return await response.json();
}

/**
 * Lists all files from the backend securely.
 */
export async function listFiles(prefix = '') {
    try {
        const response = await secureFetch(`${API_BASE_URL}/files?prefix=${encodeURIComponent(prefix)}`, {
            method: 'GET'
        });
        if (!response.ok) {
            if (response.status === 401)
                throw new Error('Unauthorized');
            throw new Error(`Failed to list files: ${response.statusText}`);
        }
        return await response.json();
    }
    catch (error) {
        console.error('API listFiles Error:', error);
        throw error;
    }
}

/**
 * Uploads a file to the backend safely with malware verification and quota checks.
 */
export async function uploadFile(file, folderId) {
    try {
        const formData = new FormData();
        formData.append('file', file);
        if (folderId) {
            formData.append('folder_id', folderId);
        }
        const response = await secureFetch(`${API_BASE_URL}/files/upload`, {
            method: 'POST',
            body: formData,
        });
        if (!response.ok) {
            const errData = await response.json().catch(() => ({}));
            throw new Error(errData.detail || `Upload failed: ${response.status}`);
        }
        return await response.json();
    }
    catch (error) {
        console.error('API uploadFile Error:', error);
        throw error;
    }
}

/**
 * Deletes a file permanently securely.
 */
export async function deleteFile(id) {
    try {
        const response = await secureFetch(`${API_BASE_URL}/files/${encodeURIComponent(id)}`, {
            method: 'DELETE'
        });
        if (!response.ok) {
            throw new Error(`Failed to delete file: ${response.statusText}`);
        }
        return await response.json();
    }
    catch (error) {
        console.error('API deleteFile Error:', error);
        throw error;
    }
}

/**
 * Toggle a file's starred state.
 */
export async function toggleStarredAPI(id) {
    const response = await secureFetch(`${API_BASE_URL}/files/${encodeURIComponent(id)}/star`, {
        method: 'PUT'
    });
    if (!response.ok)
        throw new Error(`Star toggle failed`);
    return await response.json();
}

/**
 * Toggle a file's trashed state.
 */
export async function toggleTrashedAPI(id) {
    const response = await secureFetch(`${API_BASE_URL}/files/${encodeURIComponent(id)}/trash`, {
        method: 'PUT'
    });
    if (!response.ok)
        throw new Error(`Trash toggle failed`);
    return await response.json();
}

/**
 * Move a file to a new folder (or root).
 */
export async function moveFileAPI(id, folderId) {
    const response = await secureFetch(`${API_BASE_URL}/files/${encodeURIComponent(id)}/move`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ folder_id: folderId })
    });
    if (!response.ok)
        throw new Error(`Move file failed`);
    return await response.json();
}

/**
 * Rename a file.
 */
export async function renameFileAPI(id, newName) {
    const response = await secureFetch(`${API_BASE_URL}/files/${encodeURIComponent(id)}/rename`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName })
    });
    if (!response.ok)
        throw new Error(`Rename file failed`);
    return await response.json();
}

// ---- Folders Methods ----
export async function listFolders() {
    const response = await secureFetch(`${API_BASE_URL}/folders`, {
        method: 'GET'
    });
    if (!response.ok) {
        if (response.status === 401)
            throw new Error('Unauthorized');
        throw new Error(`Failed to list folders`);
    }
    return await response.json();
}

export async function createFolderAPI(name, parentId) {
    const response = await secureFetch(`${API_BASE_URL}/folders`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, parent_id: parentId })
    });
    if (!response.ok)
        throw new Error('Failed to create folder');
    return await response.json();
}

export async function deleteFolderAPI(id) {
    const response = await secureFetch(`${API_BASE_URL}/folders/${encodeURIComponent(id)}`, {
        method: 'DELETE'
    });
    if (!response.ok)
        throw new Error('Failed to delete folder');
    return await response.json();
}

export async function renameFolderAPI(id, newName) {
    const response = await secureFetch(`${API_BASE_URL}/folders/${encodeURIComponent(id)}/rename`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName })
    });
    if (!response.ok)
        throw new Error(`Rename folder failed`);
    return await response.json();
}

export async function togglePinnedAPI(id) {
    const response = await secureFetch(`${API_BASE_URL}/folders/${encodeURIComponent(id)}/pin`, {
        method: 'PUT'
    });
    if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || `Pin toggle failed`);
    }
    return await response.json();
}

// ---- Auth Methods ----
export async function loginAPI(email, password) {
    const response = await fetch(`${API_BASE_URL}/auth/login`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password })
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Login failed');
    }
    return await response.json();
}

export async function signupAPI(name, email, password) {
    const response = await fetch(`${API_BASE_URL}/auth/signup`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, email, password })
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Signup failed');
    }
    return await response.json();
}

export async function logoutAPI() {
    try {
        await fetch(`${API_BASE_URL}/auth/logout`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
        });
    } catch (e) {
        console.error('Logout error:', e);
    }
}

export async function forgotPasswordAPI(email) {
    const response = await fetch(`${API_BASE_URL}/auth/forgot-password`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email })
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Request failed');
    }
    return await response.json();
}

export async function resetPasswordAPI(token, newPassword) {
    const response = await fetch(`${API_BASE_URL}/auth/reset-password`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, new_password: newPassword })
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Reset failed');
    }
    return await response.json();
}

// ---- Admin Methods ----
export async function adminListUsersAPI() {
    const response = await secureFetch(`${API_BASE_URL}/admin/users`);
    if (!response.ok)
        throw new Error('Failed to fetch users');
    return await response.json();
}

export async function adminDeleteUserAPI(userId) {
    const response = await secureFetch(`${API_BASE_URL}/admin/users/${encodeURIComponent(userId)}`, {
        method: 'DELETE'
    });
    if (!response.ok)
        throw new Error('Failed to delete user');
    return await response.json();
}

export async function adminSyncAPI() {
    const response = await secureFetch(`${API_BASE_URL}/admin/sync`, {
        method: 'POST'
    });
    if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || 'Global sync failed');
    }
    return await response.json();
}
