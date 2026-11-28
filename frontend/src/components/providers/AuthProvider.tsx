"use client";

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useAuthStore } from "@/stores/authStore";
import { Spinner } from "@/components/ui/spinner";

// Public routes that don't require authentication
const publicRoutes = ["/", "/login", "/register", "/verify"];

interface AuthProviderProps {
  children: React.ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, isLoading, setLoading, tokens } = useAuthStore();

  // Check if current route is public (render immediately without blocking SSR/LCP)
  const isPublicRoute = publicRoutes.some(
    (route) => pathname === route || pathname.startsWith("/verify/")
  );

  useEffect(() => {
    if (isLoading) {
      const timer = setTimeout(() => {
        setLoading(false);
      }, 50);
      return () => clearTimeout(timer);
    }

    if (!isAuthenticated && !isPublicRoute) {
      router.replace("/login");
    } else if (isAuthenticated && (pathname === "/login" || pathname === "/register")) {
      router.replace("/dashboard");
    }
  }, [isAuthenticated, isLoading, isPublicRoute, pathname, router, setLoading, tokens]);

  // Only gate protected routes behind auth check spinner
  if (!isPublicRoute && (isLoading || !isAuthenticated)) {
    return (
      <div className="flex h-screen w-screen items-center justify-center">
        <Spinner size="lg" />
      </div>
    );
  }

  return <>{children}</>;
}
