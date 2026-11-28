import { QueryClient } from "@tanstack/react-query";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 1000 * 60 * 5,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

export const queryKeys = {
  auth: {
    all: ["auth"] as const,
    me: () => ["auth", "me"] as const,
  },
  patients: {
    all: ["patients"] as const,
    lists: () => ["patients", "list"] as const,
    list: (params?: any) => ["patients", "list", params] as const,
    details: () => ["patients", "detail"] as const,
    detail: (id: string) => ["patients", "detail", id] as const,
    history: (id: string) => ["patients", "history", id] as const,
    search: (query: string) => ["patients", "search", query] as const,
  },
  visits: {
    all: ["visits"] as const,
    list: (params?: any) => ["visits", "list", params] as const,
    detail: (id: string) => ["visits", "detail", id] as const,
  },
  reports: {
    all: ["reports"] as const,
    lists: () => ["reports", "list"] as const,
    list: (params?: any) => ["reports", "list", params] as const,
    details: () => ["reports", "detail"] as const,
    detail: (id: string) => ["reports", "detail", id] as const,
    preview: (id: string) => ["reports", "preview", id] as const,
  },
  analytics: {
    summary: (range?: string) => ["analytics", "summary", range] as const,
  },
};
