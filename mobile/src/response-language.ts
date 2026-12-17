export const languageLabels = {
  ko: '한국어', ja: '일본어', en: '영어', zh: '중국어', auto: '자동',
} as const;

export type Language = keyof typeof languageLabels;
export type LanguageSetting = { response_language: Language; version: number };

export function isLanguage(value: unknown): value is Language {
  return typeof value === 'string' && Object.hasOwn(languageLabels, value);
}

export function isVersion(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

export function readLanguage(value: unknown): LanguageSetting | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const { response_language, version } = value as Partial<LanguageSetting>;
  return isLanguage(response_language) && isVersion(version) ? { response_language, version } : null;
}
