/** 与后端 domain/models.py 对齐的接口类型（手写同步，避免引入生成器依赖）。 */

export type Decision = "authentic" | "counterfeit" | "manual_review";
export type ReviewStatus = "pending" | "claimed" | "resolved" | "rejected";
export type RiskLevel = "low" | "medium" | "high";

export interface Citation {
  doc_id: string;
  title: string;
  snippet: string;
  score: number;
  source_uri: string;
  kind: string;
}

export interface ReviewItem {
  review_id: string;
  request_id: string;
  item_id: string;
  status: ReviewStatus;
  claimed_by: string | null;
  reviewer_decision: Decision | null;
  reviewer_note: string;
  review_reasons: string[];
  fused_probability: number;
  risk_level: RiskLevel;
  evidence_ids: string[];
  citations: Citation[];
  created_at: string;
}

export interface ReviewListResponse {
  items: ReviewItem[];
  summary: Record<string, number>;
}

export interface AuditEntry {
  at: string;
  actor: string;
  action: string;
  review_id: string;
  detail: string;
}
