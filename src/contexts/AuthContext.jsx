import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { loginAPI, signupAPI, logoutAPI, getMeAPI, refreshSessionAPI } from '../services/api';
import { useToast } from './ToastContext';
import { ShieldAlert, Clock, LogOut } from 'lucide-react';

const AuthContext = createContext(undefined);

const IDLE_WARNING_MS = Number(import.meta.env.VITE_IDLE_WARNING_MS) || (14 * 60 * 1000); // 14 mins default
const COUNTDOWN_SECONDS = Number(import.meta.env.VITE_IDLE_COUNTDOWN_SEC) || 60;         // 60s countdown (15m total)
const TOTAL_IDLE_MS = IDLE_WARNING_MS + (COUNTDOWN_SECONDS * 1000);
const LAST_ACTIVITY_KEY = 'cloudStorage_lastActivity';
const USER_CACHE_KEY = 'cloudStorage_user';

function clearLegacyBrowserTokens() {
    localStorage.removeItem('cloudStorage_token');
    localStorage.removeItem('cloudStorage_refreshToken');
    sessionStorage.removeItem('cloudStorage_token');
    sessionStorage.removeItem('cloudStorage_refreshToken');
    sessionStorage.removeItem(USER_CACHE_KEY);
}

function requestDesktopNotificationPermission() {
    try {
        if (typeof window !== 'undefined' && 'Notification' in window && Notification.permission === 'default') {
            Notification.requestPermission().catch(() => {});
        }
    } catch {
        // Ignore if browser blocks Notification API
    }
}

/* eslint-disable react-refresh/only-export-components */
export function AuthProvider({ children }) {
    const [user, setUser] = useState(() => {
        try {
            const stored = localStorage.getItem(USER_CACHE_KEY);
            return stored ? JSON.parse(stored) : null;
        } catch {
            return null;
        }
    });
    const [isLoading, setIsLoading] = useState(true);
    const [showIdleModal, setShowIdleModal] = useState(false);
    const [secondsLeft, setSecondsLeft] = useState(COUNTDOWN_SECONDS);
    const [isExtending, setIsExtending] = useState(false);

    const toast = useToast();
    const channelRef = useRef(null);
    const lastActivityWriteRef = useRef(0);
    const isLoggingOutRef = useRef(false);
    const showIdleModalRef = useRef(false);
    const secondsLeftRef = useRef(COUNTDOWN_SECONDS);
    const idleNotificationRef = useRef(null);
    const originalTitleRef = useRef(typeof document !== 'undefined' ? document.title : 'CloudStore');

    useEffect(() => {
        secondsLeftRef.current = secondsLeft;
    }, [secondsLeft]);

    const setIdleModalVisible = useCallback((visible) => {
        showIdleModalRef.current = visible;
        setShowIdleModal(visible);
    }, []);

    const recordActivity = useCallback((force = false) => {
        const now = Date.now();
        if (!force && now - lastActivityWriteRef.current < 5000) {
            return;
        }
        lastActivityWriteRef.current = now;
        try {
            localStorage.setItem(LAST_ACTIVITY_KEY, String(now));
        } catch {
            // Ignore storage errors
        }
    }, []);

    const clearClientSession = useCallback(() => {
        setUser(null);
        setIdleModalVisible(false);
        clearLegacyBrowserTokens();
        localStorage.removeItem(USER_CACHE_KEY);
        localStorage.removeItem('cloudStorage_files');
        localStorage.removeItem('cloudStorage_folders');
        localStorage.removeItem(LAST_ACTIVITY_KEY);
        localStorage.removeItem('cloudStorage_lastRefresh');
    }, [setIdleModalVisible]);

    const logout = useCallback(async (reason = '') => {
        if (isLoggingOutRef.current) return;
        isLoggingOutRef.current = true;
        const safeReason = typeof reason === 'string' ? reason : '';

        try {
            await logoutAPI();
        } finally {
            clearClientSession();
            if (channelRef.current) {
                channelRef.current.postMessage({ type: 'LOGOUT', reason: safeReason });
            }
            const target = safeReason ? `/login?reason=${encodeURIComponent(safeReason)}` : '/login';
            window.location.href = target;
        }
    }, [clearClientSession]);

    // 1. Hydrate session from HttpOnly cookie via /api/auth/me on mount (works seamlessly across all tabs)
    useEffect(() => {
        let active = true;
        clearLegacyBrowserTokens();

        getMeAPI()
            .then((data) => {
                if (!active) return;
                if (data && data.user) {
                    setUser(data.user);
                    localStorage.setItem(USER_CACHE_KEY, JSON.stringify(data.user));
                    if (!localStorage.getItem(LAST_ACTIVITY_KEY)) {
                        recordActivity(true);
                    }
                } else {
                    clearClientSession();
                }
            })
            .catch(() => {
                if (active) clearClientSession();
            })
            .finally(() => {
                if (active) setIsLoading(false);
            });

        return () => {
            active = false;
        };
    }, [clearClientSession, recordActivity]);

    // 2. Cross-tab sync (logout / login / extended session)
    useEffect(() => {
        if (typeof BroadcastChannel !== 'undefined') {
            channelRef.current = new BroadcastChannel('cloudstore_auth');
            channelRef.current.onmessage = (event) => {
                const { type, reason, user: syncedUser } = event.data || {};
                if (type === 'LOGOUT') {
                    clearClientSession();
                    const target = reason ? `/login?reason=${encodeURIComponent(reason)}` : '/login';
                    window.location.href = target;
                } else if (type === 'LOGIN' && syncedUser) {
                    setUser(syncedUser);
                    localStorage.setItem(USER_CACHE_KEY, JSON.stringify(syncedUser));
                    setIdleModalVisible(false);
                    recordActivity(true);
                } else if (type === 'EXTENDED') {
                    setIdleModalVisible(false);
                    setSecondsLeft(COUNTDOWN_SECONDS);
                }
            };
        }

        const handleSessionExpired = (e) => {
            const reason = e.detail?.reason || 'expired';
            clearClientSession();
            window.location.href = `/login?reason=${encodeURIComponent(reason)}`;
        };

        window.addEventListener('auth:session-expired', handleSessionExpired);

        return () => {
            window.removeEventListener('auth:session-expired', handleSessionExpired);
            if (channelRef.current) {
                channelRef.current.close();
            }
        };
    }, [clearClientSession, recordActivity, setIdleModalVisible]);

    // 3. Cross-tab wall-clock inactivity tracking & consent modal
    useEffect(() => {
        if (!user) return;

        if (!localStorage.getItem(LAST_ACTIVITY_KEY)) {
            recordActivity(true);
        }

        const checkIdleState = () => {
            const lastActivity = Number(localStorage.getItem(LAST_ACTIVITY_KEY) || String(Date.now()));
            const idleDuration = Date.now() - lastActivity;

            if (idleDuration >= TOTAL_IDLE_MS) {
                logout('inactivity');
                return 'expired';
            }

            if (idleDuration >= IDLE_WARNING_MS) {
                const remaining = Math.max(1, Math.ceil((TOTAL_IDLE_MS - idleDuration) / 1000));
                setSecondsLeft(remaining);
                if (!showIdleModalRef.current) {
                    setIdleModalVisible(true);
                }
                return 'warning';
            }

            if (showIdleModalRef.current) {
                setIdleModalVisible(false);
            }
            return 'active';
        };

        const onUserActivity = () => {
            if (showIdleModalRef.current) {
                return;
            }
            const lastActivity = Number(localStorage.getItem(LAST_ACTIVITY_KEY) || String(Date.now()));
            if (Date.now() - lastActivity >= IDLE_WARNING_MS) {
                checkIdleState();
                return;
            }
            recordActivity(false);
        };

        const onVisibilityOrFocus = () => {
            if (document.visibilityState === 'visible') {
                checkIdleState();
            }
        };

        const activityEvents = ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart'];
        activityEvents.forEach((evt) => window.addEventListener(evt, onUserActivity, { passive: true }));
        window.addEventListener('auth:activity', onUserActivity);
        window.addEventListener('focus', onVisibilityOrFocus);
        document.addEventListener('visibilitychange', onVisibilityOrFocus);

        checkIdleState();
        const interval = setInterval(checkIdleState, 1000);

        return () => {
            activityEvents.forEach((evt) => window.removeEventListener(evt, onUserActivity));
            window.removeEventListener('auth:activity', onUserActivity);
            window.removeEventListener('focus', onVisibilityOrFocus);
            document.removeEventListener('visibilitychange', onVisibilityOrFocus);
            clearInterval(interval);
        };
    }, [user, logout, recordActivity, setIdleModalVisible]);

    // 4. Blinking browser tab title + OS Desktop Notification while idle modal is active
    useEffect(() => {
        if (!showIdleModal || !user) {
            if (idleNotificationRef.current) {
                idleNotificationRef.current.close();
                idleNotificationRef.current = null;
            }
            if (typeof document !== 'undefined') {
                document.title = originalTitleRef.current || 'CloudStore';
            }
            return;
        }

        // Fire one OS-level Desktop Notification (deduplicated across tabs via `tag`)
        try {
            if ('Notification' in window && Notification.permission === 'granted' && document.hidden) {
                const notif = new Notification('CloudStore — Still there?', {
                    body: `Logging out in ${secondsLeftRef.current}s due to inactivity. Click to stay signed in.`,
                    icon: '/favicon.png',
                    tag: 'cloudstore-idle-warning',
                    requireInteraction: true,
                });
                notif.onclick = () => {
                    window.focus();
                    notif.close();
                };
                idleNotificationRef.current = notif;
            }
        } catch {
            // Ignore notification failures
        }

        let toggle = false;
        const titleInterval = setInterval(() => {
            toggle = !toggle;
            document.title = toggle
                ? `⚠️ (${secondsLeftRef.current}s) Still there? — CloudStore`
                : `🔴 Session Expiring — CloudStore`;
        }, 1000);

        return () => {
            clearInterval(titleInterval);
            document.title = originalTitleRef.current || 'CloudStore';
        };
    }, [showIdleModal, user]);

    const handleStaySignedIn = async () => {
        setIsExtending(true);
        try {
            const data = await refreshSessionAPI();
            if (data?.user) {
                setUser(data.user);
                localStorage.setItem(USER_CACHE_KEY, JSON.stringify(data.user));
            }
            recordActivity(true);
            setIdleModalVisible(false);
            setSecondsLeft(COUNTDOWN_SECONDS);
            if (channelRef.current) {
                channelRef.current.postMessage({ type: 'EXTENDED' });
            }
            toast.success('Session refreshed!');
        } catch {
            await logout('expired');
        } finally {
            setIsExtending(false);
        }
    };

    const login = async (email, password) => {
        const data = await loginAPI(email, password);
        clearLegacyBrowserTokens();
        setUser(data.user);
        localStorage.setItem(USER_CACHE_KEY, JSON.stringify(data.user));
        recordActivity(true);
        requestDesktopNotificationPermission();
        if (channelRef.current) {
            channelRef.current.postMessage({ type: 'LOGIN', user: data.user });
        }
        toast.success(`Welcome back, ${data.user.name.split(' ')[0]}!`);
    };

    const signup = async (email, password, name) => {
        const data = await signupAPI(name, email, password);
        clearLegacyBrowserTokens();
        setUser(data.user);
        localStorage.setItem(USER_CACHE_KEY, JSON.stringify(data.user));
        recordActivity(true);
        requestDesktopNotificationPermission();
        if (channelRef.current) {
            channelRef.current.postMessage({ type: 'LOGIN', user: data.user });
        }
        toast.success(`Account created successfully! Welcome!`);
    };

    return (
        <AuthContext.Provider value={{ user, login, signup, logout, isAuthenticated: !!user, isLoading }}>
            {children}

            {showIdleModal && user && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
                    <div className="w-full max-w-md bg-gray-900/95 border border-white/20 rounded-2xl p-6 shadow-2xl text-white space-y-5">
                        <div className="flex items-center gap-3">
                            <div className="p-3 rounded-xl bg-amber-500/20 border border-amber-400/30">
                                <ShieldAlert className="w-6 h-6 text-amber-400" />
                            </div>
                            <div>
                                <h2 className="text-lg font-bold">Still there?</h2>
                                <p className="text-xs text-gray-400">Session inactivity security check</p>
                            </div>
                        </div>

                        <p className="text-sm text-gray-300 leading-relaxed">
                            You have been inactive for a while. For security reasons, you will be automatically logged out unless you confirm you want to stay signed in.
                        </p>

                        <div className="flex items-center justify-center gap-2 py-2 px-4 rounded-xl bg-white/5 border border-white/10 text-amber-300 font-mono text-sm">
                            <Clock className="w-4 h-4" />
                            <span>Logging out in {secondsLeft}s</span>
                        </div>

                        <div className="flex items-center justify-end gap-3 pt-1">
                            <button
                                type="button"
                                onClick={() => logout('inactivity')}
                                disabled={isExtending}
                                className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/10 hover:bg-white/15 border border-white/10 text-sm font-medium text-gray-200 transition-all"
                            >
                                <LogOut className="w-4 h-4" />
                                Log Out
                            </button>
                            <button
                                type="button"
                                onClick={handleStaySignedIn}
                                disabled={isExtending}
                                className="px-5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-sm font-semibold text-white shadow-[0_0_15px_rgba(37,99,235,0.4)] transition-all disabled:opacity-50"
                            >
                                {isExtending ? 'Refreshing...' : 'Stay Signed In'}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </AuthContext.Provider>
    );
}

export function useAuth() {
    const context = useContext(AuthContext);
    if (context === undefined) {
        throw new Error('useAuth must be used within an AuthProvider');
    }
    return context;
}
