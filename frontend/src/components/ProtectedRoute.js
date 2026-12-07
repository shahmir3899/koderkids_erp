import React, { useState, useEffect } from "react";
import { Navigate } from "react-router-dom";
import { toast } from "react-toastify";
import { getDefaultDashboardPath } from "../constants/studentSubtypePolicy";

// Shows a message once after render, then sends the user to a page they may open.
function UnauthorizedRedirect({ to }) {
    useEffect(() => {
        toast.error("You don't have access to that page.", { toastId: "unauthorized" });
    }, []);

    return <Navigate to={to} replace />;
}

function ProtectedRoute({ element, allowedRoles, allowedStudentSubtypes }) {
    const [isAuthenticated, setIsAuthenticated] = useState(!!localStorage.getItem("access"));
    const role = localStorage.getItem("role");  // ✅ Get user role from storage
    const studentSubtype = localStorage.getItem("studentSubtype") || "";

    useEffect(() => {
        const checkAuth = () => {
            setIsAuthenticated(!!localStorage.getItem("access"));
        };

        window.addEventListener("storage", checkAuth); // ✅ Detect logout events across tabs

        return () => {
            window.removeEventListener("storage", checkAuth); // ✅ Cleanup event listener
        };
    }, []);

    // ✅ If user is not authenticated, redirect to login
    if (!isAuthenticated) {
        return <Navigate to="/login"  replace />;
    }

    // ✅ If user is authenticated but role is not allowed, redirect to their own dashboard
    if (allowedRoles && !allowedRoles.includes(role)) {
        return <UnauthorizedRedirect to={getDefaultDashboardPath(role, studentSubtype)} />;
    }

    if (
        role === "Student" &&
        Array.isArray(allowedStudentSubtypes) &&
        allowedStudentSubtypes.length > 0 &&
        !allowedStudentSubtypes.includes(studentSubtype)
    ) {
        const dashboardPath = getDefaultDashboardPath(role, studentSubtype);
        return <Navigate to={dashboardPath} replace />;
    }

    return element;
}

export default ProtectedRoute;
