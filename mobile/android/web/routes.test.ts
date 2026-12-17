import assert from 'node:assert/strict';
import test from 'node:test';
import { route, type Call } from './routes';

const version = 'e'.repeat(64);
const cursor = '00000000-0000-4000-a000-000000000001';
const now = '2026-12-12T12:00:00Z';

function bridge(result: unknown) {
  const requests: unknown[] = [];
  const call: Call = async (suffix, method = 'GET', body) => {
    requests.push([suffix, method, body]);
    return result;
  };
  call.userId = 'demo';
  return { requests, send: (path: string, method = 'GET', body?: unknown) => route(path, method, body, call) };
}

test('capabilities are local and exclude web push and pairing', async () => {
  const { requests, send } = bridge(null);
  const caps = await send('capabilities');
  assert.equal(caps.pair, false);
  assert.equal(caps.webPush, false);
  for (const key of ['device', 'profileEdit', 'instructions', 'instructionEdit', 'memoryPending', 'taskNotices', 'exhibitionReminders', 'taskPages',
    'avatars', 'voices', 'voiceSettings', 'personalVoicePreview', 'taskProcessing', 'responseLanguage', 'extract']) {
    assert.equal(caps[key], true, key);
  }
  assert.deepEqual(requests, []);
});

test('instruction drafts, saved presets and profile changes use separate signed-in operations', async () => {
  const draft = { robot_name:'도담', user_name:'윤', purpose:'독서 도우미', additional:'' };
  const generated = { persona:'읽은 부분까지만 이야기해.' };
  const saved = { ...draft, ...generated, title:'지시사항 1' };
  const item = { id:cursor, ...saved };
  const profile = { robot_name:draft.robot_name, user_name:draft.user_name, ...generated, version };
  const generator = bridge({ ...generated, secret:'hidden' });
  assert.deepEqual(await generator.send('instructions/generate','POST',{ ...draft, purpose:' 독서 도우미 ' }), generated);
  assert.deepEqual(generator.requests, [['/instructions/generate','POST',draft]]);
  const create = bridge({ ...item, private:true });
  assert.deepEqual(await create.send('instructions','POST',saved), item);
  assert.deepEqual(create.requests, [['/instructions','POST',saved]]);
  const {send, requests} = bridge({ profile:{ ...profile, user_id:'demo' }, items:[{ ...item, extra:123 }] });
  const path = 'instructions/' + item.id;
  const applying = { expected_version:version };
  assert.deepEqual(await send('instructions'), { profile, items:[item] });
  assert.deepEqual(await send(path + '/apply','POST',applying), { profile, items:[item] });
  await send(path,'DELETE');
  assert.deepEqual(requests, [['/instructions','GET',undefined], ['/' + path + '/apply','POST',applying],
    ['/' + path,'DELETE',undefined]]);
});

const edit = { source_id:cursor, expected_version:version, robot_name:'하늘', user_name:'윤',
  title:'모의 면접', persona:'질문을 한 개씩 해 줘.', document_source_id:null, use_memory:false };
const editedProfile = { user_name:edit.user_name, robot_name:edit.robot_name, persona:edit.persona, version:'a'.repeat(64) };
const editedItem = { id:cursor, user_name:edit.user_name, robot_name:edit.robot_name, persona:edit.persona,
  title:edit.title, purpose:'면접', additional:'' };
const upload = { name:'면접.pdf', data:btoa('%PDF-1.7\n%%EOF') };
const existing = { name:upload.name, pages:39 };

test('instruction editing preserves, copies, removes or uploads an entire document set', async () => {
  for (const body of [
    { ...edit, document_source_id:cursor },
    { ...edit, document_source_id:'1724682c-70f4-44b9-8424-2ea94301ad7e', use_memory:true },
    { ...edit, source_id:null, documents:[upload] },
    edit,
  ]) {
    const withFiles = !!body.document_source_id || 'documents' in body;
    const sent = withFiles ? { documents:[{ ...existing, data:upload.data }], use_memory:body.use_memory } : {};
    const expected = withFiles ? { documents:[existing], use_memory:body.use_memory } : {};
    const {send, requests} = bridge({profile:{...editedProfile,user_id:'demo'},
      items:[{...editedItem,...sent,private:'hidden'}]});
    assert.deepEqual(await send('instructions/edit','POST',{...body,title:'  '+body.title+' '}),
      {profile:editedProfile,items:[{...editedItem,...expected}]});
    assert.deepEqual(requests,[['/instructions/edit','POST',body]]);
  }
});

test('edit rejects unexpected fields, ambiguous document choices and invalid PDF data before forwarding', async () => {
  const {send,requests} = bridge(null);
  for (const key of Object.keys(edit)) {
    const body = { ...edit } as Record<string,unknown>;
    delete body[key];
    await assert.rejects(send('instructions/edit','POST',body));
  }
  for (const extra of [
    {source_id:''},{source_id:[]},{document_source_id:'../x'},{document_source_id:1},{user_id:'other'},
    {expected_version:'stale'},{title:' '},{robot_name:'x'.repeat(81)},{persona:'x'.repeat(2001)},
    {use_memory:1},{use_memory:true},{documents:[]},{documents:null},{documents:[upload,upload]},
    {documents:[{...upload,data:btoa('invalid')}]},{documents:[upload],document_source_id:cursor},
  ]) await assert.rejects(send('instructions/edit','POST',{...edit,...extra}));
  await assert.rejects(send('instructions/edit','PATCH',edit));
  await assert.rejects(send('instructions/edit?user_id=other','POST',edit));
  assert.deepEqual(requests,[]);
});

test('edited library must match the active profile, document attachment and privacy choice', async () => {
  const profile = { ...editedProfile, user_id:'demo' };
  const saved = { ...editedItem, documents:[existing], use_memory:false };
  const body = { ...edit, documents:[upload] };
  for (const result of [
    {profile:{...profile,user_id:'other'},items:[saved]}, {profile:{...profile,persona:'이전'},items:[saved]},
    {profile,items:[]}, {profile,items:[editedItem]}, {profile,items:[{...saved,title:'이전'}]},
    {profile,items:[{...saved,use_memory:true}]},
    {profile,items:[{...saved,documents:[{...existing,name:'이전.pdf'}]}]},
    {profile,items:[{...saved,documents:[{...existing,pages:61}]}]},
  ]) await assert.rejects(bridge(result).send('instructions/edit','POST',body));
  await assert.rejects(bridge({profile,items:[saved]}).send('instructions/edit','POST',edit));
  await assert.rejects(bridge({profile,items:[editedItem]}).send('instructions/edit','POST',{...edit,document_source_id:cursor}));
});

test('PDF instructions send raw data on generate or save and return metadata only', async () => {
  const draft = { robot_name:'도담', user_name:'윤', purpose:'면접 준비', additional:'' };
  const preset = { ...draft, title:'모의 면접', persona:'한 번에 하나씩 질문해.' };
  const profile = { ...draft, persona:preset.persona, user_id:'demo', version };
  const name = '면접 자료.pdf';
  const data = btoa('%PDF-1.7\n%%EOF');
  for (const use_memory of [false,true]) for (const pages of [1,30,31,39,60]) {
    const files = { documents:[{name,data}], use_memory };
    const output = { ...preset, id:cursor, documents:[{name,pages}], use_memory };
    const server = { ...output, documents:[{ name,pages,data }] };
    const generator = bridge({ persona:preset.persona, ...files });
    const create = bridge(server);
    const library = bridge({profile,items:[server]});
    assert.deepEqual(await generator.send('instructions/generate','POST',{...draft,...files}), {persona:preset.persona});
    assert.deepEqual(generator.requests, [['/instructions/generate','POST',{...draft,...files}]]);
    assert.deepEqual(await create.send('instructions','POST',{...preset,...files}),output);
    assert.deepEqual(create.requests, [['/instructions','POST',{...preset,...files}]]);
    assert.deepEqual((await library.send('instructions')).items,[output]);
    assert.deepEqual((await library.send('instructions/'+cursor+'/apply','POST',{expected_version:version})).items,[output]);
    assert.deepEqual(library.requests.at(-1), ['/instructions/'+cursor+'/apply','POST',{expected_version:version}]);
  }
});

test('PDF validation rejects wrong header, bad base64, names, document counts and missing privacy choices', async () => {
  const draft = { robot_name:'도담', user_name:'윤', purpose:'면접 준비', additional:'' };
  const doc = {name:'면접.pdf',data:btoa('%PDF-1.7\n%%EOF')};
  const {send, requests} = bridge(null);
  for (const documents of [[],[null],[doc,doc],[1,2,3,4].map(n=>({...doc,name:n+'.pdf'})),[{...doc,private:1}],
    ...['../면접.pdf','a:b.pdf','no.txt','.pdf','x'.repeat(117)+'.pdf','bad\u0000.pdf'].map(name=>[{...doc,name}]),
    ...[btoa('not a PDF'), 'data:application/pdf;base64,'+doc.data, doc.data+'!', doc.data.slice(0,-1),
        doc.data+'===', 'JVBERi3='].map(data=>[{...doc,data}])]) {
    await assert.rejects(send('instructions/generate','POST',{...draft,documents,use_memory:false}));
  }
  for (const partial of [{use_memory:true},{documents:[doc]},{documents:[doc],use_memory:0},
      {documents:[doc],use_memory:false,user_id:'another'}]) {
    await assert.rejects(send('instructions/generate','POST',{...draft,...partial}));
    await assert.rejects(send('instructions','POST',{...draft,...partial,title:'제목',persona:'지시'}));
  }
  assert.deepEqual(requests, []);
});

test('PDF metadata requires a matching privacy choice, filenames and page counts', async () => {
  const preset = { robot_name:'도담', user_name:'윤', purpose:'면접', additional:'', title:'제목', persona:'지시' };
  const profile = { ...preset, user_id:'demo', version };
  const item = { ...preset, id:cursor };
  const document = {name:'첨부.pdf',pages:1};
  for (const extra of [{use_memory:true}, {documents:[document]}, {documents:[document], use_memory:'yes'},
      {documents:[0,1,2].map(i=>({name:i+'.pdf',pages:21})),use_memory:true},
      ...[0,61,1.5,'3'].map(pages=>({documents:[{...document,pages}],use_memory:false}))]) {
    await assert.rejects(bridge({profile,items:[{...item,...extra}]}).send('instructions'));
  }
  const request = { ...preset, use_memory:false, documents:[{name:document.name,data:btoa('%PDF-1.7')}] };
  for(const extra of [{},{documents:[document],use_memory:true},{documents:[{...document,name:'다른.pdf'}],use_memory:false}]) {
    await assert.rejects(bridge({...item,...extra}).send('instructions','POST',request));
  }
});

test('instruction library preserves untrimmed legacy profiles for matching and restoration', async () => {
  const fields = { robot_name:'  도담', user_name:'윤 ', persona:'짧게 대답해.\n' };
  const profile = { ...fields, version };
  const saved = { ...fields, title:'이전 지시사항', purpose:'', additional:'', id:cursor };
  const { send } = bridge({ profile:{ ...profile,user_id:'demo' }, items:[saved] });
  assert.deepEqual(await send('instructions'), { profile, items:[saved] });
});

test('instruction requests reject mismatched accounts, malformed responses and invalid saves', async () => {
  const input = { robot_name:'나비', user_name:'은', purpose:'말벗', additional:'' };
  const { send, requests } = bridge(null);
  await assert.rejects(send('instructions/' + cursor + '/apply','POST',{ expected_version:'' }));
  await assert.rejects(send('instructions/' + cursor,'PATCH',{...input}));
  await assert.rejects(send('instructions/xxx','DELETE'));
  await assert.rejects(send('instructions','POST',{ ...input, title:'이름', persona:'x'.repeat(2001) }));
  await assert.rejects(send('instructions/generate','POST',{ ...input, purpose:'   ' }));
  await assert.rejects(send('instructions/generate','POST',{ ...input, user_id:'other' }));
  await assert.rejects(send('instructions/generate?user_id=x','POST',input));
  assert.deepEqual(requests, []);
  const profile = { robot_name:'나비', user_name:'은', persona:'안녕', user_id:'demo', version };
  await assert.rejects(bridge({ profile:{ ...profile,user_id:'other' }, items:[] }).send('instructions'));
  await assert.rejects(bridge({ profile, items:[{ ...input, user_id:'other', title:'이름', persona:'안녕', id:cursor }] }).send('instructions'));
  await assert.rejects(bridge({ persona:'  ' }).send('instructions/generate','POST',input));
  await assert.rejects(bridge({ profile, items:[null] }).send('instructions'));
});

test('only whitelisted routes, IDs, methods and query parameters are accepted', async () => {
  const { requests, send } = bridge(null);
  for (const path of ['../profile', 'users/demo', 'facts?user_id=demo', 'usage?before=not-a-uuid',
    'tasks?bucket=pending_overdue&offset=01', 'tasks?limit=10', 'tasks?bucket=pending_upcoming&limit=501',
    'tasks?bucket=pending_overdue&offset=1&offset=2', 'tasks?bucket=pending_overdue&limit=-1']) {
    await assert.rejects(send(path));
  }
  for (const path of ['tasks/..', 'facts/a%2fb', 'device', 'facts/55?user_id=x', 'tasks/5/sub']) {
    await assert.rejects(send(path, 'DELETE', { confirm: true, revision: 0 }));
  }
  await assert.rejects(send('device/pair', 'POST', { code: '1234' }));
  await assert.rejects(send('sessions/../extract', 'POST', { confirm: true }));
  await assert.rejects(send('settings', 'PATCH', {}));
  assert.deepEqual(requests, []);
});

test('lists keep the BFF pagination contract and reject another account', async () => {
  const { requests, send } = bridge([{ user_id: 'demo' }]);
  await send('facts');
  await send('sessions');
  await send('tasks');
  await send('tasks?offset=50&limit=50&bucket=pending_upcoming');
  await send('tasks?bucket=pending_overdue');
  assert.deepEqual(requests, ['/facts?include_expired=true', '/sessions', '/future-tasks?limit=500',
    '/future-tasks?bucket=pending_upcoming&limit=50&offset=50',
    '/future-tasks?bucket=pending_overdue&limit=100&offset=0'].map(suffix => [suffix, 'GET', undefined]));
  await assert.rejects(bridge([{ user_id: 'other' }]).send('sessions'));
  await assert.rejects(bridge(null).send('tasks'));
  const page = bridge({ items: [], next_cursor: null });
  await page.send('usage');
  await page.send('usage?before=' + cursor);
  assert.deepEqual(page.requests, [['/usage-sessions?limit=20', 'GET', undefined],
    ['/usage-sessions?limit=20&before=' + cursor, 'GET', undefined]]);
  await assert.rejects(bridge({ items: [{ user_id: 'other', usage_id: cursor, started_at: now,
    duration_seconds: 120, status: 'completed' }], next_cursor: null }).send('usage'));
});

test('profile and response language preserve version guards and hide upstream fields', async () => {
  const profile = { user_name: '사용자', robot_name: '로봇', persona: '짧게 답변', version };
  const { requests, send } = bridge({ ...profile, user_id: 'demo', extra: 'private' });
  assert.deepEqual(await send('profile/preferences'), profile);
  const patch = { user_name: '사용자', robot_name: '로봇', persona: '짧게 답변', expected_version: version };
  assert.deepEqual(await send('profile/preferences', 'PATCH', { ...patch, user_name: ' 사용자 ', user_id: 'other' }), profile);
  await assert.rejects(send('profile/preferences', 'PATCH', { ...patch, expected_version: 'old' }));
  await assert.rejects(bridge({ ...profile, user_id: 'other' }).send('profile/preferences'));
  assert.deepEqual(requests, [['/profile', 'GET', undefined], ['/profile', 'PATCH', patch]]);
  const lang = bridge({ response_language: 'ko', version: 2, extra: 'omit' });
  const update = { response_language: 'ko', expected_version: 1 };
  assert.deepEqual(await lang.send('response-language'), { response_language: 'ko', version: 2 });
  await lang.send('response-language', 'PUT', update);
  await assert.rejects(lang.send('response-language', 'PUT', { ...update, user_id: 'other' }));
  assert.deepEqual(lang.requests, [['/response-language', 'GET', undefined], ['/response-language', 'PUT', update]]);
  await assert.rejects(lang.send('response-language', 'PUT', { ...update, expected_version: 2 }));
});

test('status returns only counts and normalized processing status', async () => {
  const pending = bridge({ pending_count: 3, batch_size: 5, prompt: 'omit' });
  assert.deepEqual(await pending.send('memory-pending'), { pending_count: 3, batch_size: 5 });
  assert.deepEqual(pending.requests, [['/memory-pending/status', 'GET', undefined]]);
  const processing = bridge({ pending_count: 0, last_session_id: null, last_processed_at: null, last_result: null });
  assert.deepEqual(await processing.send('task-processing'), { pending_count: 0, last_processed_at: null, last_result: null });
  assert.deepEqual(processing.requests, [['/task-processing/status', 'GET', undefined]]);
  await assert.rejects(bridge({ pending_count: 0, batch_size: 0 }).send('memory-pending'));
  await assert.rejects(bridge({ pending_count: 1 }).send('task-processing'));
});

test('facts preserve the exact previous content and extraction and deletes require confirmation', async () => {
  const { requests, send } = bridge({});
  await assert.rejects(send('facts/3', 'PATCH', { content: '새 내용' }));
  await assert.rejects(send('facts/3', 'DELETE', { confirm: false }));
  await assert.rejects(send('sessions/s-1/extract', 'POST'));
  await send('facts/3', 'PATCH', { content: ' 새 내용 ', expected_content: ' 원문 ', user_id: 'other' });
  await send('facts/3', 'DELETE', { confirm: true });
  await send('sessions/s-1/extract', 'POST', { confirm: true });
  assert.deepEqual(requests, [
    ['/facts/3', 'PATCH', { content: '새 내용', expected_content: ' 원문 ' }],
    ['/facts/3', 'DELETE', undefined], ['/sessions/s-1/extract', 'POST', undefined],
  ]);
});

test('task edits preserve precision, date validation and revision checking', async () => {
  const { requests, send } = bridge({});
  const task = { title: '시연', revision: 4, due_date: '2026-12-17', status: 'pending', time_precision: 'hour', due_time: '10:00' };
  await assert.rejects(send('tasks/42', 'PATCH', { ...task, due_date: '2026-02-30' }));
  await assert.rejects(send('tasks/42', 'PATCH', { ...task, due_time: '24:00' }));
  await assert.rejects(send('tasks/42', 'DELETE', { confirm: true }));
  await assert.rejects(send('tasks/42', 'DELETE', { revision: 4 }));
  for (const due_time of ['10:00', '10:15', null]) await send('tasks/42', 'PATCH', { ...task, due_time, task_id: 42 });
  await send('tasks/42', 'DELETE', { confirm: true, revision: 4 });
  assert.deepEqual(requests, [
    ['/future-tasks/42', 'PATCH', task],
    ['/future-tasks/42', 'PATCH', { ...task, due_time: '10:15', time_precision: 'minute' }],
    ['/future-tasks/42', 'PATCH', { ...task, due_time: null, time_precision: 'date' }],
    ['/future-tasks/42', 'DELETE', { revision: 4 }],
  ]);
});

test('settings normalize hours and reject duplicate days or invalid frequency', async () => {
  const { requests, send } = bridge({});
  const week = Array.from({ length: 7 }, (_, day) => ({ day, enabled: day === 0, hours: [23, 10] }));
  const settings = { enabled: true, timezone: 'Asia/Seoul', settings_version: 0, pause_until: null,
    weekly_schedule: week, proactive_frequency: 'medium', windows: [{ day: 0, start: '23:00', end: '24:00' }] };
  await assert.rejects(send('settings', 'PUT', { ...settings, weekly_schedule: [...week.slice(0, 6), week[0]] }));
  await assert.rejects(send('settings', 'PUT', { ...settings, proactive_frequency: 'always' }));
  await assert.rejects(send('settings', 'PUT', { ...settings, timezone: 'Unknown/Unknown' }));
  await send('device');
  await send('settings');
  await send('settings', 'PUT', { ...settings, user_id: 'other' });
  assert.deepEqual(requests, [['/device', 'GET', undefined], ['/proactive-settings', 'GET', undefined],
    ['/proactive-settings', 'PUT', { ...settings, weekly_schedule: week.map(d => ({ ...d, hours: [10, 23] })) }]]);
});

test('exhibition actions require confirmation, sanitize title and retain version', async () => {
  const { requests, send } = bridge({});
  const data = { action: 'prepare', confirm: true, version };
  await assert.rejects(send('exhibition/reminders', 'POST', data));
  await assert.rejects(send('exhibition/reminders', 'POST', { ...data, action: 'reset', confirm: false }));
  await send('exhibition/reminders');
  await send('exhibition/reminders', 'POST', { ...data, title: ' 테스트 ' });
  await send('exhibition/reminders', 'POST', { ...data, action: 'reset', title: 'unused' });
  assert.deepEqual(requests, [['/exhibition/reminders', 'GET', undefined],
    ['/exhibition/reminders', 'POST', { ...data, title: '테스트' }],
    ['/exhibition/reminders', 'POST', { ...data, action: 'reset' }]]);
});

test('deliveries, task notices and receipts use the app contract', async () => {
  const { requests, send } = bridge([]);
  await send('deliveries');
  await send('deliveries/d_1/received', 'POST');
  assert.deepEqual(requests, [['/reminder-deliveries', 'GET', undefined], ['/reminder-deliveries/d_1/received', 'POST', undefined]]);
  const feed = bridge({ items: [], server_time: now });
  assert.deepEqual(await feed.send('task-notices'), { items: [], server_time: now, unseen_count: 0 });
  assert.deepEqual(feed.requests, [['/task-notices', 'GET', undefined]]);
  const receipt = { notice_id: 'f'.repeat(32), seen_at: now, dismissed_at: now };
  const status = bridge({ ...receipt, extra: true });
  for (const action of ['seen', 'dismiss']) {
    const path = 'task-notices/' + receipt.notice_id + '/' + action;
    await assert.rejects(status.send(path, 'POST', { unexpected: true }));
    await assert.rejects(bridge({ ...receipt, notice_id: 'a'.repeat(32) }).send(path, 'POST'));
    assert.deepEqual(await status.send(path, 'POST', {}), receipt);
    assert.deepEqual(status.requests.at(-1), ['/' + path, 'POST', undefined]);
  }
  assert.equal(status.requests.length, 2);
});
