/**
 * The shapes the API returns.
 *
 * Hand written rather than generated, and deliberately narrower than the API's
 * OpenAPI schema: the dashboard reads a subset, and a generated client would
 * make every optional field optional everywhere and push the null handling into
 * the components.
 */

export type ScoreBand = "tier_a" | "tier_b" | "tier_c" | "archive";

export type ApplicationStatus =
  | "discovered"
  | "scored"
  | "queued"
  | "prepared"
  | "submitted"
  | "acknowledged"
  | "assessment"
  | "screen"
  | "interviewing"
  | "onsite"
  | "offer"
  | "rejected"
  | "withdrawn"
  | "ghosted"
  | "closed";

export interface JobSummary {
  id: string;
  company: string;
  company_domain: string | null;
  title: string;
  role: string;
  location: string;
  remote_type: string;
  employment_type: string;
  apply_url: string;
  status: ApplicationStatus;
  score: number | null;
  band: ScoreBand | null;
  explanation: string | null;
  strongest_matches: string[];
  missing_skills: string[];
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  salary_posted: boolean;
  posted_at: string | null;
  first_seen_at: string;
  last_seen_at: string;
  closed_at: string | null;
  days_live: number | null;
  age_days_when_seen: number | null;
  sources: string[];
  source_confidence: "full" | "partial";
  is_agency_repost: boolean;
  flags: string[];
  extraction_method: string | null;
}

export interface ScoreComponent {
  name: string;
  weight: number;
  raw: number;
  points: number;
  detail: string;
}

export interface Sighting {
  adapter: string;
  source_tier: string;
  source_confidence: string;
  url: string;
  first_seen_at: string;
  last_seen_at: string;
  missed_runs: number;
}

export interface Requirements {
  min_years_experience: number | null;
  max_years_experience: number | null;
  required_skills: string[];
  preferred_skills: string[];
  required_degree: string | null;
  requires_clearance: boolean;
  requires_citizenship: boolean;
  sponsorship_statement: string;
  seniority: string;
  remote_policy: string;
  onsite_days_per_week: number | null;
  domain_tags: string[];
  tech_stack: string[];
  red_flags: string[];
}

export interface JobDetail extends JobSummary {
  description: string;
  description_hash: string;
  requirements: Requirements | null;
  components: ScoreComponent[];
  matched_skills: string[];
  band_reason: string;
  sightings: Sighting[];
  filter_rule: string | null;
  filter_reason: string | null;
  filter_flags: { rule: string; action: string; reason: string }[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface TodayBatch {
  items: JobSummary[];
  cap: number;
  prepared_today: number;
  submitted_today: number;
  remaining: number;
  generated_at: string;
}

export interface AdapterRun {
  adapter: string;
  outcome: "succeeded" | "failed" | "skipped" | "disabled";
  postings_returned: number;
  requests_made: number;
  duration_seconds: number;
  disabled_reason: string | null;
  error_count: number;
}

export interface Run {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "succeeded" | "partial" | "failed";
  trigger: string;
  raw_postings: number;
  new_postings: number;
  merged_postings: number;
  closed_postings: number;
  filtered_postings: number;
  scored_postings: number;
  adapters: AdapterRun[];
}

export interface Stats {
  open_postings: number;
  closed_postings: number;
  filtered_postings: number;
  agency_reposts: number;
  by_band: Record<string, number>;
  by_status: Record<string, number>;
  by_source: Record<string, number>;
  score_histogram: { bucket: string; low: number; high: number; count: number }[];
  skill_gaps: { skill: string; kind: string; postings: number }[];
  last_run: Run | null;
}

export interface KeywordDelta {
  before: number;
  after: number;
  change: number;
  required_before: number;
  required_after: number;
  gained: string[];
  lost: string[];
}

export interface DiffBullet {
  id: string;
  score: number;
  matched: string[];
  locked?: boolean;
  reason: string;
  text: string;
}

export interface DiffRole {
  role_id: string;
  header: string;
  kept: DiffBullet[];
  dropped: DiffBullet[];
}

export interface TailoringDiff {
  summary_variant: string;
  summary_reason: string;
  variants_considered: { id: string; score: number; matched: string[] }[];
  roles: DiffRole[];
  skills_order: { group: string; matched: string[]; items: string[] }[];
  unmatched_posting_tags: string[];
  keyword_coverage: KeywordDelta;
  body_coverage: KeywordDelta;
  pages: number;
  fit_attempts: {
    attempt: number;
    budget: number;
    bullets: number;
    pages: number;
    lines: number;
    slack: number;
    action: string;
  }[];
}

export interface AnswerEntry {
  key: string;
  label: string;
  value: string | null;
  kind: string;
  source: string;
  confidence: number;
  note: string;
  needs_attention: boolean;
}

export interface AnswerSheet {
  posting_id: string;
  company: string;
  title: string;
  answers: AnswerEntry[];
  needs_attention: string[];
}

export interface CoverLetter {
  posting_id: string;
  company: string;
  title: string;
  text: string;
  lines: { kind: string; text: string; source: string; template: string | null }[];
  slots: Record<string, string>;
  needs_review: boolean;
  review_note: string;
  unfilled_slots: string[];
}

export interface PreparedSummary {
  job_id: string;
  batch_id: string | null;
  company: string;
  title: string;
  score_total: number | null;
  score_band: ScoreBand | null;
  apply_url: string;
  resume_variant: string;
  resume_page_count: number;
  bullets_selected: string[];
  keyword_coverage_before: number;
  keyword_coverage_after: number;
  needs_attention: string[];
  letter_needs_review: boolean;
  letter_review_note: string;
  prepared_at: string;
}

export interface PreparedDetail extends PreparedSummary {
  tailoring_diff: TailoringDiff;
  answer_sheet: AnswerSheet;
  cover_letter: CoverLetter;
  open_questions: string[];
}
