import { test, expect, type Page } from '@playwright/test';

const original = '88888888-7777-4777-8777-000000000021';
const other = '88888888-7777-4777-8777-000000000022';
async function fixture(page:Page, missing=false, seed?:'active'|'inactive'|'legacy') {
  const userId = 'testing';
  const old = {robot_name:'하루',user_name:'민수',persona:'일정을 챙겨 줘.'};
  const data = {
    profile: {...old,version:'a'.repeat(64)},
    items: [] as (typeof old & {title:string;purpose:string;additional:string;id:string;
      documents?:{name:string;pages:number}[];use_memory?:boolean})[],
    edits: [] as unknown[],
    generated: [] as unknown[], saved: [] as unknown[], writes: [] as string[], fail:false, mismatch:false,
    pdfError:null as {status:number;code?:string}|null,
  };
  if (seed) {
    data.items.push({...old,persona:seed==='inactive'?'면접을 진행해 줘.':old.persona,
      title:'면접 준비',purpose:'',additional:'',id:original,
      documents:[{name:'기존.pdf',pages:39}],use_memory:true},
      {...old,persona:'질문을 읽어 줘.',title:'질문 목록',purpose:'',additional:'',id:other,
        documents:[{name:'문제.pdf',pages:17},{name:'목록.pdf',pages:4}],use_memory:false});
  }
  await page.route('**/api/v1/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice('/api/v1/'.length);
    const ok = (data:unknown)=>route.fulfill({json:{success:true,data}});
    const error = (status:number,code?:string)=>route.fulfill({status,json:{success:false,message:'요청 실패',code}});
    if (path==='auth') return ok({authenticated:true});
    if (path==='profile') return ok({userId,userName:data.profile.user_name,robotName:data.profile.robot_name});
    if (path==='capabilities') return ok({facts:true,schemaAvailable:true,instructions:true,profileEdit:true,instructionEdit:seed!=='legacy'});
    if (path==='profile/preferences') {
      if(req.method()==='PATCH'){
        data.writes.push(path);
        data.profile = {...req.postDataJSON(),version:'b'.repeat(64)};
      }
      return ok(data.profile);
    }
    if (!path.startsWith('instructions')) return ok([]);
    if (req.headers()['x-mindmate-account'] !== userId) data.mismatch=true;
    if (missing) return error(404);
    const snapshot = () => ok({items:data.items,profile:data.profile});
    if (req.method()==='GET') return snapshot();
    if (path==='instructions/generate') {
      data.generated.push(req.postDataJSON());
      if (data.fail) return error(503);
      if (data.pdfError) return error(data.pdfError.status,data.pdfError.code);
      if (req.postDataJSON().documents) return ok({persona:'경험과 역량을 묻는 면접관이다. 질문은 한 번에 하나씩 하고, 답변에 맞는 꼬리 질문을 이어간다. 마지막에 구체적인 피드백을 준다.'});
      return ok({persona:'고민을 듣고 반말로 짧게 대답한다.'});
    }
    data.writes.push(path);
    if (path==='instructions/edit') {
      const body = req.postDataJSON();
      data.edits.push(body);
      if (data.pdfError) return error(data.pdfError.status,data.pdfError.code);
      if (body.expected_version!==data.profile.version || data.fail) return error(409);
      const {robot_name,user_name,persona,title} = body;
      const documents = body.documents?.map(({name}:{name:string})=>({name,pages:12}))
        ?? data.items.find(item=>item.id===body.document_source_id)?.documents;
      const item = {robot_name,user_name,persona,title,purpose:'',additional:'',
        id:'88888888-7777-4777-8777-'+String(22+data.edits.length).padStart(12,'0'),documents,use_memory:body.use_memory};
      data.items = [item,...data.items.filter(i=>i.id!==body.source_id)];
      data.profile = {robot_name,user_name,persona,version:'d'.repeat(64)};
      return snapshot();
    }
    if (path==='instructions') {
      const preset = {...req.postDataJSON(),id:'88888888-7777-4777-8777-000000000001'};
      data.saved.push(req.postDataJSON());
      if (data.pdfError) return error(data.pdfError.status,data.pdfError.code);
      if (preset.documents) preset.documents=preset.documents.map(({name}:{name:string},i:number)=>({name,pages:i===0?39:4}));
      data.items.unshift(preset);
      return ok(preset);
    }
    const item = data.items.find(i=>i.id===path.split('/')[1]);
    if (!item) return error(404);
    if (req.method()==='DELETE') {
      data.items = data.items.filter(i=>i!==item);
      return snapshot();
    }
    if (req.postDataJSON().expected_version!==data.profile.version) return error(409);
    data.items.push({...old,id:'88888888-7777-4777-8777-000000000002',title:'이전 지시사항',purpose:'',additional:''});
    data.profile = {...item,version:'c'.repeat(64)};
    return snapshot();
  });
  await page.goto('/');
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  return data;
}

test('review, edit and save before applying a preset, recover stale profile and delete inactive',async ({page})=>{
  const data = await fixture(page);
  const button=(name:string)=>page.getByRole('button',{name,exact:true});
  const dialog=page.getByRole('dialog');
  await button('지시사항 만들기').click();
  await expect(dialog.getByLabel('로봇 이름')).toHaveValue('하루');
  await expect(dialog.getByLabel('사용자 이름')).toHaveValue('민수');
  await expect(button('지시사항 전송')).toBeDisabled();
  await dialog.getByLabel('로봇 이름').fill('도담');
  await expect(dialog.locator('#new-wake')).toContainText('도담아');
  await dialog.getByLabel('사용자 이름').fill('지수');
  await dialog.getByLabel('로봇의 역할').fill('고민 들어 주기');
  await dialog.getByLabel('추가 지시사항').fill('짧은 반말');
  await button('지시사항 전송').click();
  await expect(dialog.getByLabel('지시사항 제목')).toHaveValue('지시사항 1');
  expect(data.generated).toEqual([{robot_name:'도담',user_name:'지수',purpose:'고민 들어 주기',additional:'짧은 반말'}]);
  await dialog.getByLabel('대화 지시사항').fill('반말로 고민을 듣는다.');
  await button('다시 작성').click();
  data.fail=true;
  await button('지시사항 전송').click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await expect(dialog.getByLabel('추가 지시사항')).toHaveValue('짧은 반말');
  expect(data.writes).toEqual([]);
  await button('이전 결과').click();
  await expect(dialog.getByLabel('대화 지시사항')).toHaveValue('반말로 고민을 듣는다.');
  await button('저장').click();
  await expect(dialog.getByText('저장 완료')).toBeVisible();
  expect(data.profile.robot_name).toBe('하루');
  data.profile.version='b'.repeat(64);
  await button('적용').click();
  await expect(page.getByText('설정이나 목록이 바뀌었습니다.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:/지시사항 1/}).click();
  await button('적용').click();
  await expect(button('지수')).toBeVisible();
  await expect(page.getByRole('button',{name:/지시사항 1.*적용 중/})).toBeVisible();
  expect(data.profile).toMatchObject({robot_name:'도담',user_name:'지수',persona:'반말로 고민을 듣는다.'});
  await page.getByRole('button',{name:/이전 지시사항/}).click();
  await button('삭제').click();
  await expect(dialog.getByText('계정에서 이 지시사항을 삭제할까요?')).toBeVisible();
  expect(data.items).toHaveLength(2);
  await button('삭제').click();
  await expect(page.getByText('삭제 완료')).toBeVisible();
  expect(data.items).toHaveLength(1);
  expect(data.mismatch).toBe(false);
});

test('save existing settings without AI and switch to direct editor',async ({page})=>{
  const data=await fixture(page);
  await page.getByText('현재 지시사항 보기').click();
  await page.getByRole('button',{name:'현재 설정 보관'}).click();
  await page.getByRole('button',{name:'저장',exact:true}).click();
  const dialog=page.getByRole('dialog');
  await expect(dialog.getByText('적용 중')).toBeVisible();
  await expect(dialog.getByRole('button',{name:'삭제'})).toHaveCount(0);
  expect(data.generated).toHaveLength(0);
  await dialog.getByRole('button',{name:'닫기'}).click();
  await page.getByRole('button',{name:'직접 수정'}).click();
  await expect(dialog.getByLabel('대화 지시사항')).toHaveValue('일정을 챙겨 줘.');
});

test('legacy API still exposes manual profile editor',async ({page})=>{
  await fixture(page,true);
  await expect(page.getByLabel('로봇 이름')).toHaveValue('하루');
});

function pdf(name:string) {
  return {name,mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.7\n% '+name+'\n%%EOF')};
}

test('edit applied instructions with the original PDFs, preserve manual edits on conflict',async({page})=>{
  const data=await fixture(page,false,'active');
  const dialog=page.getByRole('dialog');
  await page.getByRole('button',{name:/면접 준비.*적용 중/}).click();
  await dialog.getByRole('button',{name:'수정',exact:true}).click();
  await expect(dialog.getByRole('button',{name:'저장 및 적용'})).toBeDisabled();
  await expect(dialog.getByRole('checkbox')).toBeChecked();
  await dialog.getByRole('checkbox').uncheck();
  await expect(dialog.getByRole('button',{name:'저장 및 적용'})).toBeEnabled();
  await dialog.getByRole('checkbox').check();
  await expect(dialog.getByText('기존.pdf')).toBeVisible();
  await dialog.getByLabel('지시사항 제목').fill('새 면접 설정');
  await dialog.getByLabel('대화 지시사항').fill('하루는 매일 질문을 읽어 줘.');
  await dialog.getByLabel('로봇 이름').fill('형주');
  await dialog.getByLabel('사용자 이름').fill('지수');
  await dialog.getByRole('button',{name:'지시사항의 이름도 변경'}).click();
  data.fail=true;
  const save = dialog.getByRole('button',{name:'저장 및 적용'});
  await save.click();
  await expect(dialog.getByRole('alert')).toContainText('설정이 바뀌었습니다');
  await expect(dialog.getByLabel('대화 지시사항')).toHaveValue('형주는 매일 질문을 읽어 줘.');
  data.fail=false;
  await save.click();
  await expect(page.getByRole('button',{name:/새 면접 설정.*적용 중/})).toBeVisible();
  expect(data.edits[1]).toEqual({source_id:original,document_source_id:original,use_memory:true,
    robot_name:'형주',user_name:'지수',title:'새 면접 설정',persona:'형주는 매일 질문을 읽어 줘.',expected_version:'a'.repeat(64)});
  expect(data.generated).toEqual([]);
  expect(data.mismatch).toBe(false);
});

test('restore PDF set from the library to an unsaved current profile without reupload',async({page})=>{
  const data=await fixture(page,false,'inactive');
  await page.getByRole('button',{name:'직접 수정'}).click();
  const dialog=page.getByRole('dialog');
  await expect(dialog.getByRole('button',{name:'PDF 첨부'})).toBeVisible();
  await dialog.getByRole('combobox',{name:'보관함에서 가져오기'}).selectOption(other);
  await expect(dialog.getByText('목록.pdf')).toBeVisible();
  await expect(dialog.getByText('문제.pdf')).toBeVisible();
  await expect(dialog.getByRole('checkbox')).not.toBeChecked();
  await expect(dialog.getByLabel('대화 지시사항')).toHaveValue('일정을 챙겨 줘.');
  expect(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth)).toBeTruthy();
  await dialog.getByRole('button',{name:'저장 및 적용'}).click();
  await expect(page.getByRole('button',{name:/지시사항 1.*PDF 2개.*적용 중/})).toBeVisible();
  expect(data.edits[0]).toMatchObject({source_id:null,document_source_id:other,use_memory:false});
  expect(data.edits[0]).not.toHaveProperty('documents');
  expect(data.items).toHaveLength(3);
  expect(data.mismatch).toBe(false);
});

test('replace all saved PDFs with a new upload and recover from PDF errors before removing explicitly',async({page})=>{
  const data=await fixture(page,false,'active');
  const dialog=page.getByRole('dialog');
  await page.getByRole('button',{name:'직접 수정'}).click();
  const replacement=pdf('새자료.pdf');
  const input=dialog.locator('input[type=file]');
  await input.setInputFiles(replacement);
  await expect(dialog.getByText('기존.pdf')).toHaveCount(0);
  await expect(dialog.getByText(/기존 문서를 모두 교체/)).toBeVisible();
  await dialog.getByRole('button',{name:'새자료.pdf 제거'}).click();
  await expect(dialog.getByText('기존.pdf')).toBeVisible();
  await expect(dialog.getByRole('checkbox')).toBeChecked();
  await expect(dialog.getByRole('button',{name:'저장 및 적용'})).toBeDisabled();
  await input.setInputFiles(replacement);
  data.pdfError={status:422,code:'PDF_PASSWORD'};
  const save=dialog.getByRole('button',{name:'저장 및 적용'});
  await save.click();
  await expect(dialog.getByRole('alert')).toContainText('암호가 필요');
  await expect(dialog.getByText('새자료.pdf')).toBeVisible();
  data.pdfError=null;
  await save.click();
  await expect(dialog).toHaveCount(0);
  expect(data.edits[1]).toMatchObject({source_id:original,document_source_id:null,use_memory:false,
    documents:[{name:replacement.name,data:replacement.buffer.toString('base64')}]});
  const updatedId = data.items[0].id;
  expect(updatedId).not.toBe(original);
  await page.getByRole('button',{name:'직접 수정'}).click();
  await dialog.getByRole('button',{name:'문서 제거'}).click();
  await expect(dialog.getByText(/개인 기억 사용이 기본값/)).toBeVisible();
  await save.click();
  await expect(dialog).toHaveCount(0);
  expect(data.edits[2]).toMatchObject({source_id:updatedId,document_source_id:null,use_memory:false});
  expect(data.edits[2]).not.toHaveProperty('documents');
  expect(data.mismatch).toBe(false);
});

test('editing a different saved item can import another set and apply without changing its source',async({page})=>{
  const data=await fixture(page,false,'active');
  await page.getByRole('button',{name:/질문 목록/}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByRole('button',{name:'수정',exact:true}).click();
  await dialog.getByRole('combobox').selectOption(original);
  await expect(dialog.getByText('기존.pdf')).toBeVisible();
  await expect(dialog.getByRole('checkbox')).not.toBeChecked();
  await dialog.getByRole('checkbox').check();
  await dialog.getByRole('button',{name:'저장 및 적용'}).click();
  await expect(page.getByRole('button',{name:/질문 목록.*PDF 1개.*적용 중/})).toBeVisible();
  expect(data.items.find(item=>item.id===original)?.documents).toEqual([{name:'기존.pdf',pages:39}]);
  expect(data.edits[0]).toMatchObject({source_id:other,document_source_id:original,use_memory:true});
});

test('unarchived text-only direct editing uses profile patch, attaching a PDF uses edit',async({page})=>{
  const data=await fixture(page);
  const dialog=page.getByRole('dialog');
  await page.getByRole('button',{name:'직접 수정'}).click();
  await dialog.getByLabel('대화 지시사항').fill('면접 연습');
  await dialog.getByRole('button',{name:'저장 및 적용'}).click();
  await expect(dialog).toHaveCount(0);
  expect(data.writes).toEqual(['profile/preferences']);
  await page.getByRole('button',{name:'직접 수정'}).click();
  await dialog.locator('input[type=file]').setInputFiles(pdf('취업 면접.pdf'));
  await dialog.getByRole('button',{name:'저장 및 적용'}).click();
  await expect(dialog).toHaveCount(0);
  expect(data.edits[0]).toMatchObject({source_id:null,document_source_id:null,use_memory:false,
    expected_version:'b'.repeat(64),persona:'면접 연습'});
});

test('legacy server cannot detach an active PDF through text-only direct editing',async({page})=>{
  await fixture(page,false,'legacy');
  await expect(page.getByRole('button',{name:'직접 수정'})).toBeDisabled();
  await expect(page.getByText(/서버를 업데이트/)).toBeVisible();
  await page.getByRole('button',{name:/면접 준비.*적용 중/}).click();
  await expect(page.getByRole('dialog').getByRole('button',{name:'수정'})).toHaveCount(0);
});

test('attach PDFs explicitly, keep the reviewed files on retry, save and apply with past memory off',async ({page},testInfo)=>{
  const data = await fixture(page);
  const dialog = page.getByRole('dialog');
  const button = (name:string)=>page.getByRole('button',{name,exact:true});
  const screenshots = process.env.MINDMATE_UI_PREVIEW;
  const capture = async (name:string) => {
    expect(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth)).toBeTruthy();
    if (screenshots) await page.screenshot({path:screenshots+'/'+testInfo.project.name+'-'+name+'.png',scale:'css'});
  };
  await button('지시사항 만들기').click();
  await button('면접 연습').click();
  await expect(dialog.getByLabel('로봇의 역할')).toHaveValue(/면접관/);
  await expect(dialog.getByLabel('추가 지시사항')).toHaveValue(/꼬리 질문/);
  const file = dialog.locator('input[type=file]');
  await expect(file).toHaveAttribute('accept','application/pdf');
  await capture('empty');
  const files=[pdf('모의 면접 질문.pdf'),pdf('지원 직무 안내.pdf')];
  const memory = page.getByRole('checkbox',{name:'개인 기억 함께 사용'});
  await file.setInputFiles(files[0]);
  await expect(memory).not.toBeChecked();
  await capture('attached');
  await file.setInputFiles(files[1]);
  await file.setInputFiles(pdf('세 번째.pdf'));
  await expect(button('PDF 첨부')).toBeDisabled();
  await button('세 번째.pdf 제거').click();
  await expect(button('PDF 첨부')).toBeEnabled();
  await expect(dialog.getByText(/OpenAI/)).toBeVisible();
  expect(data.generated).toEqual([]);
  const docs = files.map(({name,buffer})=>({name,data:buffer.toString('base64')}));
  await button('지시사항 전송').click();
  await expect(dialog.getByLabel('대화 지시사항')).toHaveValue(/면접관/);
  expect(data.generated).toHaveLength(1);
  expect(data.generated[0]).toMatchObject({documents:docs,use_memory:false});
  expect(data.writes).toEqual([]);
  await dialog.getByLabel('지시사항 제목').fill('직무 면접 연습');
  await dialog.getByLabel('지시사항 제목').blur();
  await capture('review');
  await button('다시 작성').click();
  await button('지원 직무 안내.pdf 제거').click();
  await memory.check();
  data.pdfError={status:422};
  await button('지시사항 전송').click();
  await expect(dialog.getByRole('alert')).toContainText('글자를 선택');
  expect(data.generated[1]).toMatchObject({documents:[docs[0]],use_memory:true});
  await button('이전 결과').click();
  data.pdfError=null;
  await expect(dialog.getByText('지원 직무 안내.pdf')).toBeVisible();
  await button('저장').click();
  await expect(dialog.getByText('저장 완료')).toBeVisible();
  expect(data.saved[0]).toMatchObject({title:'직무 면접 연습',documents:docs,use_memory:false});
  await expect(dialog.getByText('4쪽')).toBeVisible();
  await expect(dialog.getByText('39쪽')).toBeVisible();
  await button('삭제').click();
  await expect(dialog.getByText(/검색용 문서 2개를 함께 삭제/)).toBeVisible();
  await button('취소').click();
  await button('적용').click();
  await expect(page.getByText('개인 기억 미사용')).toBeVisible();
  await expect(page.getByRole('button',{name:/직무 면접 연습.*PDF 2개.*적용 중/})).toBeVisible();
  await button('직접 수정').click();
  await expect(dialog.getByText('지원 직무 안내.pdf')).toBeVisible();
  await expect(dialog.getByRole('checkbox',{name:'개인 기억 함께 사용'})).not.toBeChecked();
  await button('닫기').click();
  await expect(dialog).toHaveCount(0);
  await page.evaluate(()=>window.scrollTo(0,0));
  if (screenshots) await page.screenshot({path:screenshots+'/'+testInfo.project.name+'-active.png',scale:'css'});
  expect(data.mismatch).toBe(false);
});

test('PDF errors identify the remedy without losing the draft or reviewed document',async ({page})=>{
  const data=await fixture(page);
  await page.getByRole('button',{name:'지시사항 만들기'}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByRole('button',{name:'면접 연습'}).click();
  await expect(dialog.getByText('텍스트 PDF 최대 3개 · 합계 6 MiB, 60쪽 이하')).toBeVisible();
  await dialog.locator('input[type=file]').setInputFiles(pdf('면접.pdf'));
  for (const [status,code,remedy] of [
    [413,'PDF_PAGE_LIMIT','전체 쪽수를 60쪽'],
    [413,'PDF_TEXT_LIMIT','글자 수'],
    [422,'PDF_PASSWORD','암호가 필요'],
    [422,'PDF_NO_TEXT','문자 인식'],
    [422,'PDF_UNREADABLE','다시 저장'],
    [413,undefined,'6 MiB'],
  ] as const) {
    data.pdfError={status,code};
    await dialog.getByRole('button',{name:'지시사항 전송'}).click();
    await expect(dialog.getByRole('alert')).toContainText(remedy);
    await expect(dialog.getByText('면접.pdf')).toBeVisible();
  }
  data.pdfError=null;
  await dialog.getByRole('button',{name:'지시사항 전송'}).click();
  await dialog.getByLabel('지시사항 제목').fill('면접 자료 연습');
  data.pdfError={status:413,code:'PDF_PAGE_LIMIT'};
  await dialog.getByRole('button',{name:'저장',exact:true}).click();
  await expect(dialog.getByRole('alert')).toContainText('전체 쪽수를 60쪽');
  await expect(dialog.getByLabel('지시사항 제목')).toHaveValue('면접 자료 연습');
  await expect(dialog.getByText('면접.pdf')).toBeVisible();
});

test('ignore invalid and duplicate PDFs and revert to an unmodified plain request after removal',async ({page})=>{
  const data=await fixture(page);
  await page.getByRole('button',{name:'지시사항 만들기'}).click();
  const dialog=page.getByRole('dialog');
  const file=dialog.locator('input[type=file]');
  await dialog.getByLabel('추가 지시사항').fill('존댓말');
  await dialog.getByRole('button',{name:'면접 연습'}).click();
  await expect(dialog.getByLabel('추가 지시사항')).toHaveValue('존댓말');
  await file.setInputFiles(pdf('사진.jpg'));
  await expect(dialog.getByRole('alert')).toContainText('PDF 파일만');
  await file.setInputFiles(pdf('자료.pdf'));
  await file.setInputFiles(pdf('자료.pdf'));
  await expect(dialog.getByRole('alert')).toContainText('같은 이름');
  await file.setInputFiles({...pdf('크기.pdf'),buffer:Buffer.alloc(6*1024*1024)});
  await expect(dialog.getByRole('alert')).toContainText('6 MiB');
  await dialog.getByRole('checkbox').check();
  await dialog.getByRole('button',{name:'자료.pdf 제거'}).click();
  await expect(dialog.getByRole('checkbox')).toHaveCount(0);
  await file.setInputFiles({...pdf('깨짐.pdf'),buffer:Buffer.from('invalid')});
  await expect(dialog.getByRole('checkbox')).not.toBeChecked();
  await dialog.getByRole('button',{name:'지시사항 전송'}).click();
  await expect(dialog.getByRole('alert')).toContainText('읽을 수 없습니다');
  expect(data.generated).toEqual([]);
  await dialog.getByRole('button',{name:'깨짐.pdf 제거'}).click();
  await dialog.getByRole('button',{name:'지시사항 전송'}).click();
  await expect(dialog.getByLabel('지시사항 제목')).toBeVisible();
  await dialog.getByRole('button',{name:'저장',exact:true}).click();
  await expect(dialog.getByText('저장 완료')).toBeVisible();
  for (const req of [data.generated[0],data.saved[0]]) {
    expect(req).not.toHaveProperty('documents');
    expect(req).not.toHaveProperty('use_memory');
  }
});
