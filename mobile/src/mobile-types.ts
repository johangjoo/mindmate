export interface Profile { userId: string; userName: string; robotName: string | null }
export interface Capabilities {
  avatars?: boolean;
  taskNotices?: boolean;
  webPush?: boolean;
  taskProcessing?: boolean;
  profileEdit?: boolean;
  instructions?: boolean;
  instructionEdit?: boolean;
  responseLanguage?: boolean;
  memoryPending?: boolean;
  exhibitionReminders?: boolean;
  voices?: boolean;
  voiceSettings?: boolean;
  personalVoicePreview?: boolean;
  usage?: boolean;
  taskDelete?: boolean;
  schemaAvailable: boolean; facts: boolean; sessions: boolean; factEdit: boolean; factDelete: boolean;
  tasks: boolean; taskEdit: boolean; device: boolean; pair: boolean; settings: boolean; deliveries: boolean; extract: boolean;
}

export type AvatarFrame = 'idle' | 'talk_1' | 'talk_2';
export interface AvatarRecord {
  avatar_id: string; name: string; status: 'queued' | 'generating' | 'ready' | 'error';
  progress: number; revision: number; created_at: string; updated_at: string; error: string | null;
  frames: Partial<Record<AvatarFrame, { url: string; sha256: string; bytes: number; width: number; height: number }>>;
}
export interface AvatarSelection { avatar_id: string; revision: number }
export interface AvatarLibrary {
  avatars: AvatarRecord[]; selection: AvatarSelection | null; selection_version: number;
  limits: { max_bytes: number; max_avatars: number };
}

export interface TaskProcessingStatus {
  pending_count: number;
  last_processed_at: string | null;
  last_result: { created: number; updated: number; cancelled: number; completed: number; duplicates: number; stale: number } | null;
}
export interface UsageSession {
  usage_id: string; started_at: string; ended_at: string | null; character_id: string;
  duration_seconds: number; status: 'active' | 'completed' | 'interrupted';
  end_reason: string | null; confirmed_only: boolean;
}
export interface UsagePage { items: UsageSession[]; next_cursor: string | null }
export interface Fact {
  memory_id: number; content: string; summary_for_prompt?: string | null; created_at: string;
  event_time?: string | null; scope?: string; owner_character_id?: string | null; valid_until?: string | null;
  source_session_id?: string | null; domain_tags?: string[];
}
export interface SessionRecord {
  session_id: string; session_date: string; character_id?: string | null;
  transcript: { role: 'user' | 'assistant'; text: string }[];
}
export interface Task {
  task_id: number; title: string; due_date: string | null; due_time: string | null; timezone: string;
  scheduled_at: string | null; time_precision: 'unspecified' | 'date' | 'hour' | 'minute';
  status: 'pending' | 'completed' | 'cancelled' | 'expired'; revision?: number; needs_clarification: boolean;
  source_quote?: string | null;
  reminder_not_before?: string | null; delete_after_delivery?: boolean;
}
export interface Device {
  device_id: string; name: string; online: boolean; last_seen_at: string | null;
  applied_settings_version: number | null; revision: number;
}
export interface ProactiveSettings {
  proactive_frequency?: 'high' | 'medium' | 'low';
  enabled: boolean; timezone: string; windows: { day: number; start: string; end: string }[];
  weekly_schedule?: WeeklyDay[] | null;
  pause_until: string | null; settings_version: number; applied_settings_version: number | null;
}
export interface WeeklyDay { day: number; enabled: boolean; hours: number[] }
