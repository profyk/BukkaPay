import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";

export interface KycSubmission {
  id: string;
  user_id: string;
  user_email: string;
  full_name: string;
  document_type: "passport" | "national_id" | "driver_license" | string | null;
  document_number: string | null;
  status: "pending" | "approved" | "rejected" | string;
  submitted_at: string | null;
  reviewed_at?: string;
  rejection_reason?: string;
  // Private storage references; open them with a short-lived signed link (never shown directly).
  document_front_url?: string | null;
  document_back_url?: string | null;
  selfie_url?: string | null;
}

export const KYC_QUERY_KEY = ["kyc"];

export function useKyc() {
  return useQuery({
    queryKey: KYC_QUERY_KEY,
    queryFn: async () => {
      const { data } = await api.get("/admin/kyc");
      // The API answers in camelCase (userEmail, fullName…); this page's type is snake_case.
      const snake = (k: string) => k.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);
      const rows = ((data as any).kyc ?? data) as Record<string, unknown>[];
      return rows.map((r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [snake(k), v]))) as unknown as KycSubmission[];
    },
  });
}

export function useKycActions() {
  const queryClient = useQueryClient();

  const approveKyc = useMutation({
    mutationFn: async (id: string) => {
      await api.post(`/admin/kyc/${id}/approve`);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KYC_QUERY_KEY }),
  });

  const rejectKyc = useMutation({
    mutationFn: async ({ id, reason }: { id: string; reason: string }) => {
      await api.post(`/admin/kyc/${id}/reject`, { reason });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KYC_QUERY_KEY }),
  });

  return { approveKyc, rejectKyc };
}
