/** 轻量 API 客户端：统一注入 X-API-Key、统一错误映射（零第三方依赖）。 */

import type { AuditEntry, ReviewItem, ReviewListResponse, ReviewStatus } from "./types";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function authHeaders(apiKey: string): Record<string, string> {
  return { "Content-Type": "application/json", "X-API-Key": apiKey };
}

async function request<T>(
  path: string,
  apiKey: string,
  init: RequestInit = {},
): Promise<T> {
  const resp = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers: { ...authHeaders(apiKey), ...(init.headers ?? {}) },
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      /* 响应体非 JSON，保留 statusText */
    }
    throw new ApiError(detail, resp.status);
  }
  return (await resp.json()) as T;
}

export function listReviews(
  apiKey: string,
  status?: ReviewStatus,
): Promise<ReviewListResponse> {
  const query = status ? `?status=${status}` : "";
  return request<ReviewListResponse>(`/api/v1/reviews${query}`, apiKey);
}

export function claimReview(apiKey: string, reviewId: string): Promise<ReviewItem> {
  return request<ReviewItem>(`/api/v1/reviews/${reviewId}/claim`, apiKey, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function resolveReview(
  apiKey: string,
  reviewId: string,
  decision: "authentic" | "counterfeit",
  note: string,
): Promise<ReviewItem> {
  return request<ReviewItem>(`/api/v1/reviews/${reviewId}/resolve`, apiKey, {
    method: "POST",
    body: JSON.stringify({ decision, note }),
  });
}

export function rejectReview(
  apiKey: string,
  reviewId: string,
  note: string,
): Promise<ReviewItem> {
  return request<ReviewItem>(`/api/v1/reviews/${reviewId}/reject`, apiKey, {
    method: "POST",
    body: JSON.stringify({ note }),
  });
}

export function listAudit(apiKey: string, limit = 100): Promise<{ entries: AuditEntry[] }> {
  return request<{ entries: AuditEntry[] }>(`/api/v1/audit?limit=${limit}`, apiKey);
}
