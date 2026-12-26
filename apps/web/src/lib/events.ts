import { api } from "./api";

export type InteractionEventType =
  | "CLICKED"
  | "WATCH_STARTED"
  | "COMPLETED"
  | "SAVED"
  | "SKIPPED"
  | "LIKED"
  | "DISLIKED";

export function localClockFields(): {
  created_at_utc: string;
  local_date: string;
  local_time: string;
  utc_offset_minutes: number;
} {
  const now = new Date();
  const offset = -now.getTimezoneOffset();
  const step = Math.round(offset / 15) * 15;
  const clamped = Math.max(-720, Math.min(840, step));
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  const hours = String(now.getHours()).padStart(2, "0");
  const minutes = String(now.getMinutes()).padStart(2, "0");
  return {
    created_at_utc: now.toISOString(),
    local_date: `${year}-${month}-${day}`,
    local_time: `${hours}:${minutes}`,
    utc_offset_minutes: clamped,
  };
}

export async function sendInteractionEvent(params: {
  eventType: InteractionEventType;
  titleId: string;
  surface: "recommendations" | "catalog";
  exposureId?: string | null;
  listPosition?: number | null;
}): Promise<void> {
  const event: Record<string, unknown> = {
    event_type: params.eventType,
    title_id: params.titleId,
    surface: params.surface,
    ...localClockFields(),
  };
  if (params.exposureId) event.exposure_id = params.exposureId;
  if (params.listPosition !== undefined && params.listPosition !== null) {
    event.list_position = params.listPosition;
  }
  await api.post("/api/interactions/events/", { events: [event] });
}

export async function submitRating(titleId: string, value: number): Promise<void> {
  const now = localClockFields();
  await api.post("/api/ratings/", {
    title_id: titleId,
    value,
    local: {
      date: now.local_date,
      time: now.local_time,
      utc_offset_minutes: now.utc_offset_minutes,
    },
  });
}
