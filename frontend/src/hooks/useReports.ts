"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { reportsApi, type ReportGenerateRequest } from "@/lib/api";
import { queryKeys } from "@/lib/queryClient";
import type { Report, ReportUpdatePayload } from "@/types";

export function useReports(params?: {
  visit_id?: string;
  patient_id?: string;
  status?: string;
  report_type?: string;
  search?: string;
  skip?: number;
  limit?: number;
}) {
  return useQuery({
    queryKey: queryKeys.reports.list(params),
    queryFn: () => reportsApi.list(params),
  });
}

export function useReport(id: string) {
  return useQuery({
    queryKey: queryKeys.reports.detail(id),
    queryFn: () => reportsApi.get(id),
    enabled: !!id,
  });
}

export function useReportPreview(id: string) {
  return useQuery({
    queryKey: queryKeys.reports.preview(id),
    queryFn: () => reportsApi.getPreview(id),
    enabled: !!id,
  });
}

export function useGenerateReport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (data: ReportGenerateRequest) => reportsApi.generate(data),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.reports.list({ visit_id: variables.visit_id }),
      });
      queryClient.invalidateQueries({ queryKey: queryKeys.reports.lists() });
    },
  });
}

export function useUpdateReport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ id, data }: { id: string; data: Partial<Report> | ReportUpdatePayload }) =>
      reportsApi.update(id, data),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.reports.detail(variables.id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.reports.preview(variables.id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.reports.lists() });
    },
  });
}

export function useDeleteReport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (id: string) => reportsApi.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.reports.lists() });
    },
  });
}

export function useDownloadReport() {
  return useMutation({
    mutationFn: async (input: string | { id: string; reportNumber?: string }) => {
      const id = typeof input === "string" ? input : input.id;
      const reportNumber = typeof input === "string" ? undefined : input.reportNumber;
      await reportsApi.downloadPdf(id, reportNumber);
      return id;
    },
  });
}

export function useExportHtmlReport() {
  return useMutation({
    mutationFn: async (input: string | { id: string; reportNumber?: string }) => {
      const id = typeof input === "string" ? input : input.id;
      const reportNumber = typeof input === "string" ? undefined : input.reportNumber;
      await reportsApi.exportStandaloneHtml(id, reportNumber);
      return id;
    },
  });
}

export function useVerifyReport() {
  return useMutation({
    mutationFn: (reportNumber: string) => reportsApi.verify(reportNumber),
  });
}
