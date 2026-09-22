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
  /** What the posting asks for. null means it named no number, which is most of them. */
  min_years_experience: number | null;
  max_years_experience: number | null;
  seniority: string | null;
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
  /** Decided by the Python state machine, never by a list kept in this file. */
  already_sent: boolean;
  /**
   * The same score folded into the four dimensions a recruiter reads it in,
   * plus the top five missing keywords. Arithmetic on the components, so the
   * two views cannot disagree about the total.
   */
  recruiter_score: RecruiterScore | null;
}

export interface RecruiterDimension {
  key: string;
  label: string;
  points: number;
  available: number;
  detail: string;
}

export interface RecruiterScore {
  total: number;
  dimensions: RecruiterDimension[];
  missing_keywords: string[];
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
  /**
   * When the most recent ingestion run started. A posting first seen at or
   * after this came out of that run. Measured from the run rather than from
   * midnight, because two runs in one day would otherwise blur together.
   */
  new_since: string | null;
  new_count: number;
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
  status: ApplicationStatus;
  /** Decided by the Python state machine, never by a list kept in this file. */
  already_sent: boolean;
}

export interface PreparedDetail extends PreparedSummary {
  tailoring_diff: TailoringDiff;
  answer_sheet: AnswerSheet;
  cover_letter: CoverLetter;
  open_questions: string[];
}

export interface AnalyticsCohort {
  label: string;
  applications: number;
  responses: number;
  positive: number;
  response_rate: number | null;
  positive_rate: number | null;
  reliable: boolean;
  note: string;
}

export interface Analytics {
  generated_at: string;
  min_sample: number;
  funnel: { stage: string; count: number; from_previous: number | null; from_top: number | null }[];
  response_rate: {
    overall: AnalyticsCohort;
    by_source: AnalyticsCohort[];
    by_band: AnalyticsCohort[];
    by_salary_posted: AnalyticsCohort[];
    by_days_live_when_applied: AnalyticsCohort[];
    by_resume_variant: AnalyticsCohort[];
  };
  time_to_response: {
    count: number;
    median_days: number | null;
    p25_days: number | null;
    p75_days: number | null;
    distribution: { bucket: string; count: number }[];
    reliable: boolean;
  };
  keyword_coverage: {
    points: {
      job_id: string;
      company: string;
      coverage_after: number;
      coverage_before: number;
      variant: string;
      responded: boolean;
      score: number | null;
    }[];
    mean_coverage_when_answered: number | null;
    mean_coverage_when_silent: number | null;
    reliable: boolean;
    note: string;
  };
  volume: { week: string; applications: number; responses: number }[];
  fill_reliability: {
    vendor: string;
    runs: number;
    filled_anything: number;
    mean_fields_filled: number;
    mean_left_for_you: number;
    blocked: number;
    submitted: number;
  }[];
  caveats: string[];
}

export interface DigestItem {
  job_id: string;
  company: string;
  title: string;
  score?: number;
  days_old?: number;
  platform?: string | null;
  due_in_days?: number;
  days_since?: number;
  days_since_submitted?: number;
}

export interface DigestPayload {
  generated_at: string;
  window_hours: number;
  new_tier_a: DigestItem[];
  assessment_deadlines: DigestItem[];
  stale_applications: DigestItem[];
  follow_ups_waiting: DigestItem[];
  needs_review: number;
  empty: boolean;
  markdown: string;
}

export interface FollowUp {
  id: number;
  job_id: string;
  company: string;
  title: string;
  subject: string;
  body: string;
  days_since_submitted: number;
  dismissed: boolean;
  sent_by_user: boolean;
  can_be_sent_by_this_system: false;
  created_at: string;
}

export interface ReviewMessage {
  message_id: string;
  sender: string;
  subject: string;
  snippet: string;
  classification: string;
  confidence: number;
  classification_reason: string;
  match_reason: string;
  job_id: string | null;
  received_at: string | null;
}

export interface TimelineEvent {
  kind: string;
  from_status: string | null;
  to_status: string | null;
  summary: string;
  detail: Record<string, unknown>;
  source: string;
  occurred_at: string;
}

/** One source's output, split by band. The shape /stats/market returns. */
export interface MarketSource {
  source: string;
  total: number;
  tier_a: number;
  tier_b: number;
  tier_c: number;
  archive: number;
  good_share: number;
}

export interface MarketYears {
  bucket: string;
  count: number;
  /** False for the "not stated" bucket, which no experience rule ever judges. */
  judged: boolean;
}

export interface MarketDay {
  day: string;
  count: number;
  tier_a: number;
}

export interface MarketSkill {
  skill: string;
  postings: number;
}

export interface Market {
  by_source_band: MarketSource[];
  by_years: MarketYears[];
  discovery: MarketDay[];
  top_skills: MarketSkill[];
  window_days: number;
}
