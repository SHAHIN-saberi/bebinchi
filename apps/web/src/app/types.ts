/** Wire types, copied field-for-field from §16.10. */

export interface TitleCard {
  id: string;
  title_fa: string | null;
  title_original: string;
  title_en: string | null;
  content_type: "film" | "series" | "animation";
  animation_subtype: "feature" | "series" | null;
  release_year: number | null;
  age_band: string;
  age_rating_is_fallback: boolean;
  genres: Array<{ key: string; label_fa: string }>;
  poster_url: string | null;
}

export interface TitleDetail extends TitleCard {
  synopsis_fa: string | null;
  synopsis_en?: string | null;
  runtime_minutes: number | null;
  directors: Array<{ person_id: string; name: string }>;
  cast: Array<{ person_id: string; name: string; role: "actor" | "voice_actor" }>;
  moods: Array<{ key: string; label_fa: string; intensity: number | null }>;
  advisories: Array<{
    key: string;
    label_fa: string;
    presence: "present" | "absent" | "unknown";
    presence_label_fa: string;
    severity: number | null;
  }>;
  series: {
    series_id: string;
    series_title: string;
    season_count: number | null;
    episode_count: number | null;
  } | null;
  similar: Array<{
    id: string;
    title_fa: string | null;
    title_original: string;
    release_year: number | null;
    age_band: string;
    poster_url?: string | null;
  }>;
  age_warning_fa: string;
}

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface RecommendationItem {
  title_id: string;
  position: number;
  reason_codes: string[];
  score_bucket: "high" | "medium" | "low";
}

export interface RecommendationBatch {
  results: RecommendationItem[];
  next_cursor: string | null;
  snapshot_id: string;
  has_more: boolean;
  exposure_id: string | null;
  model_version: string;
}

export interface Comment {
  id: string;
  title_id: string;
  body: string;
  contains_spoiler: boolean;
  status: "pending" | "approved" | "rejected";
  created_at_utc: string;
  updated_at_utc: string;
  author: { display_name: string };
  is_own: boolean;
}

export interface CommentBatch {
  results: Comment[];
  has_more: boolean;
  next_cursor: string | null;
}

export interface Profile {
  id: string;
  email: string;
  display_name: string | null;
  age_years: number | null;
  role: "admin" | "operator" | "moderator" | "user";
  personalization_opt_in: boolean;
  personalization_consent_at: string | null;
  date_joined: string;
  last_login: string | null;
}

export interface AccountRow {
  id: string;
  short_id: string;
  display_name: string | null;
  role: Profile["role"];
  personalization_opt_in: boolean;
  is_active: boolean;
  date_joined: string;
}
