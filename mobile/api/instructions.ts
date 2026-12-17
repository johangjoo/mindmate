// Both clients use the same allowlist and return only fields used by the editor.
// The upstream account and credentials come from the session, never from the form.
type Context = {
  userId: string;
  call: (path: string, method: string, body?: unknown, timeout?: number) => Promise<any>;
  profile: (data: unknown) => { user_name: string | null; robot_name: string | null; persona: string | null };
  invalid: () => Error;
  invalidResponse: () => Error;
};
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
const version = /^[a-f0-9]{64}$/;
const maxPdfBytes = 6 * 1024 * 1024;
// Allow JSON, Korean form text and padding of separately encoded documents.
export const maxInstructionJson = 8 * 1024 * 1024 + 64 * 1024;

function field(value: unknown, max: number, fail: () => Error, required = true) {
  if (typeof value !== 'string' || value.length > 2 * max || value.includes('\0') || (required && !value.trim()) ||
      Array.from(value).length > max) throw fail();
  return value.trim();
}

function pdfBytes(data: unknown, fail: () => Error) {
  // Decode the header and final block only. The server owns document parsing.
  if (typeof data !== 'string' || data.length < 8 || data.length > maxPdfBytes / 3 * 4 ||
      data.length % 4 || !/^[A-Za-z0-9+/]+={0,2}$/.test(data) ||
      !atob(data.slice(0, 8)).startsWith('%PDF-') ||
      btoa(atob(data.slice(-4))) !== data.slice(-4)) throw fail();
  return data.length / 4 * 3 - (data.endsWith('==') ? 2 : data.endsWith('=') ? 1 : 0);
}

function documents<T>(value: any, fail: () => Error, parse: (d: any, name: string) => T) {
  if (value?.documents === undefined && value?.use_memory === undefined) return {};
  if (typeof value.use_memory !== 'boolean' || !Array.isArray(value.documents) ||
      value.documents.length < 1 || value.documents.length > 3) throw fail();
  const names = new Set<string>();
  const files: T[] = [];
  for (const file of value.documents) {
    const name = field(file?.name, 120, fail);
    if (!/\.pdf$/i.test(name) || !name.slice(0, -4).trim() || /[\\/:\x00-\x1f\x7f]/.test(name) ||
        names.has(name)) throw fail();
    names.add(name);
    files.push(parse(file, name));
  }
  return { documents: files, use_memory: value.use_memory as boolean };
}

function attachments(value: any, fail: () => Error) {
  let bytes = 0;
  return documents(value, fail, (file, name) => {
    if (Object.keys(file).length !== 2) throw fail();
    bytes += pdfBytes(file.data, fail);
    if (bytes > maxPdfBytes) throw fail();
    return { name, data: file.data as string };
  });
}

function metadata(value: any, fail: () => Error) {
  let total = 0;
  return documents(value, fail, (file, name) => {
    const pages = file.pages;
    if (!Number.isInteger(pages) || pages < 1) throw fail();
    total += pages;
    if (total > 60) throw fail();
    return { name, pages: pages as number };
  });
}

function draft(b: any, fail: () => Error, generating: boolean) {
  return {
    user_name: field(b?.user_name, 80, fail),
    robot_name: field(b.robot_name, 80, fail),
    purpose: field(b.purpose, 500, fail, generating),
    additional: field(b.additional, 1500, fail, false),
  };
}

function preset(b: any, fail: () => Error) {
  return { ...draft(b, fail, false), title: field(b.title, 60, fail), persona: field(b.persona, 2000, fail) };
}

export async function instructionRoute(path: string, method: string, body: any, ctx: Context) {
  const { call, invalid, invalidResponse } = ctx;
  function expectFields(count: number) {
    if (body === undefined && count === 0) return;
    if (!body || typeof body !== 'object' || Array.isArray(body) || Object.keys(body).length !== count) throw invalid();
  }
  function owned(data: any) {
    if (!data || typeof data !== 'object' || Array.isArray(data) ||
        ('user_id' in data && data.user_id !== ctx.userId)) throw invalidResponse();
    return data;
  }
  function item(raw: unknown) {
    const value = owned(raw);
    if (typeof value.id !== 'string' || !uuid.test(value.id)) throw invalidResponse();
    // Backups can contain legacy whitespace. Active-profile matching compares
    // the exact stored values, so trim new submissions only.
    const fields = preset(value, invalidResponse);
    return { id: value.id, ...fields, user_name: value.user_name, robot_name: value.robot_name, persona: value.persona,
      ...metadata(value, invalidResponse) };
  }
  function library(raw: unknown) {
    const value = owned(raw);
    if (!Array.isArray(value.items)) throw invalidResponse();
    const items: unknown[] = value.items;
    return { profile: ctx.profile(value.profile), items: items.map(item) };
  }
  if (method === 'POST' && path === 'instructions/generate') {
    const files = attachments(body, invalid);
    expectFields(files.documents ? 6 : 4);
    const response = owned(await call('/instructions/generate', method, { ...draft(body, invalid, true), ...files }, 95000));
    return { persona: field(response.persona, 2000, invalidResponse) };
  }
  if (method === 'POST' && path === 'instructions/edit') {
    const uploading = body?.documents !== undefined;
    expectFields(uploading ? 9 : 8);
    const { source_id, document_source_id, expected_version, use_memory } = body;
    const validId = (value: unknown) => value === null || (typeof value === 'string' && uuid.test(value));
    if (!validId(source_id) || !validId(document_source_id) ||
        typeof expected_version !== 'string' || !version.test(expected_version) ||
        typeof use_memory !== 'boolean' || (uploading && document_source_id !== null) ||
        (!uploading && document_source_id === null && use_memory)) throw invalid();
    const files = uploading ? attachments(body, invalid).documents : undefined;
    const edit = {
      source_id, expected_version, document_source_id, use_memory,
      user_name: field(body.user_name, 80, invalid), robot_name: field(body.robot_name, 80, invalid),
      title: field(body.title, 60, invalid), persona: field(body.persona, 2000, invalid),
      ...(files ? { documents: files } : {}),
    };
    const edited = library(await call('/instructions/edit', method, edit, 95000));
    const matches = (value: typeof edited.profile) => value.user_name === edit.user_name &&
      value.robot_name === edit.robot_name && value.persona === edit.persona;
    const saved = edited.items.find(matches);
    if (!matches(edited.profile) || !saved || saved.title !== edit.title) throw invalidResponse();
    if (files || document_source_id !== null) {
      if (!saved.documents || saved.use_memory !== use_memory ||
          (files && (saved.documents.length !== files.length ||
            files.some(doc => !saved.documents?.some(s => s.name === doc.name))))) throw invalidResponse();
    } else if (saved.documents) throw invalidResponse();
    return edited;
  }
  if (path === 'instructions' && method === 'POST') {
    const files = attachments(body, invalid);
    expectFields(files.documents ? 8 : 6);
    const saved = item(await call('/instructions', method, { ...preset(body, invalid), ...files }, 95000));
    if (saved.use_memory !== files.use_memory || saved.documents?.length !== files.documents?.length ||
        files.documents?.some(doc => !saved.documents?.some(s => s.name === doc.name))) throw invalidResponse();
    return saved;
  }
  if (path === 'instructions' && method === 'GET') {
    expectFields(0);
    return library(await call('/instructions', method));
  }
  const parts = path.split('/');
  if (parts[0] !== 'instructions' || !uuid.test(parts[1])) throw invalid();
  const suffix = '/instructions/' + parts[1];
  if (method === 'DELETE' && parts.length === 2) {
    expectFields(0);
    return library(await call(suffix, method));
  }
  if (method === 'POST' && parts.length === 3 && parts[2] === 'apply') {
    expectFields(1);
    if (typeof body.expected_version !== 'string' || !version.test(body.expected_version)) throw invalid();
    return library(await call(suffix + '/apply', method, { expected_version: body.expected_version }));
  }
  throw invalid();
}
