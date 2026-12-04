import { Navigate, useLocation } from 'react-router';
import { useAuth } from '../contexts/AuthContext';

export function ProtectedRoute({ children }) {
    const { isAuthenticated, isLoading } = useAuth();
    if (isLoading) {
        return (<div className="min-h-screen bg-black flex items-center justify-center">
        <div className="w-10 h-10 border-4 border-blue-500/20 border-t-blue-500 rounded-full animate-spin"/>
      </div>);
    }
    if (!isAuthenticated) {
        return <Navigate to="/login" replace/>;
    }
    return <>{children}</>;
}

export function AdminProtectedRoute({ children }) {
    const { isAuthenticated, user, isLoading } = useAuth();
    const location = useLocation();
    if (isLoading) {
        return (<div className="min-h-screen bg-black flex items-center justify-center">
        <div className="w-10 h-10 border-4 border-indigo-500/20 border-t-indigo-500 rounded-full animate-spin"/>
      </div>);
    }
    if (!isAuthenticated || !user?.isAdmin) {
        return <Navigate to="/login?admin=true" state={{ from: location }} replace/>;
    }
    return <>{children}</>;
}
