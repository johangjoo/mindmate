export type Voice = {
  voice_id: string; name: string; status: 'processing' | 'review' | 'ready' | 'error';
  transcript: string; revision: number; duration_s?: number | null; detected_language?: string | null;
};
export type CustomVoice = { voice_id: string; revision: number; tts_model: string };
export type Preference = {mode: 'realtime'; voice: string} | ({mode: 'custom'} & CustomVoice);
export type VoicePreferencesData = {version: number; preference: Preference | null; realtime_voices: string[]};
export type Library = {voices: Voice[]; selection: CustomVoice | null; limits: {max_voices: number}};
