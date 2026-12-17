'use strict';
(() => {
  // Reuse the product's socket, controls, avatar sync, settings and lifecycle.
  const header = document.querySelector('header');
  $('home').before(header);
  header.querySelector('.brand').after($('network'),$('rehearsalMode'));
  header.querySelector('.top-actions').prepend($('studioTools'));
  $('home').append($('wakeResult'),$('rehearsalNotice'));
  $('setupBox').after($('rehearsalSettings'));
  $('camera').setAttribute('aria-label','카메라');
  label('camera','카메라');
  $('wakeCheck').hidden = $('wakeCheck').nextElementSibling.hidden = true;
  $('powerCamera').onclick = () => camera(!snapshot.camera_enabled);
  $('reminders').onclick = () => $('auto').click();
  $('analyze').onclick = () => $('scene').click();
  $('clearCaptions').onclick = () => send('clear_captions');
  $('zen').onclick = () => {
    const quiet = document.body.classList.toggle('quiet');
    const action = quiet ? '조작 버튼 표시' : '조작 버튼 숨기기';
    $('zen').setAttribute('aria-pressed', String(quiet));
    $('zen').setAttribute('aria-label',action);
    $('zen').title = action + ' (H)';
    setIcon('zen',quiet?'eyeIcon':'hideIcon');
    $('zen').blur();
  };
  document.addEventListener('keydown',e=>{
    if(e.repeat||e.ctrlKey||e.metaKey||e.altKey||$('drawer').open) return;
    if(e.code==='KeyH') $('zen').click();
    if(e.code==='KeyC') $('clearCaptions').click();
  });
  function write(id,value) {
    const element = $(id);
    if(element.textContent!==value) element.textContent = value;
  }

  const rehearsalDialog=$('rehearsalDialog');
  let revision, noticeTimer, lastNotice='', pendingReset=false, resetTimer;
  function rehearsalBlock(s) {
    if(!connected || !$('network').classList.contains('online')) return '연결 대기 중';
    if(s.rehearsal_busy || pendingReset) return '시연 설정 변경 중';
    if(s.mode==='saving' || s.memory_status==='saving') return '대화 저장 중';
    if(s.mode!=='idle' || s.wake_testing) return '대화 종료 후 변경 가능';
    if(['collecting','analyzing','draining'].includes(s.scene_status)) return '장면 분석 후 변경 가능';
    return '';
  }
  function switchRehearsal(leave) {
    if(rehearsalBlock(snapshot)) return;
    const fields=leave?{}:{title:$('rehearsalTitle').value.trim(),due:$('rehearsalDue').value.slice(0,5)};
    rehearsalDialog.close();
    if($('drawer').open) $('drawer').close();
    pendingReset=true;
    clearTimeout(resetTimer);
    resetTimer=setTimeout(()=>{ pendingReset=false; render(); },1500);
    send(leave?'leave_rehearsal':'reset_rehearsal',fields);
    render();
  }
  function updateStartTime() {
    const value=$('rehearsalDue').valueAsNumber;
    const minutes=value/60000-20;
    const time=new Date(value-20*60000);
    write('rehearsalStart',Number.isFinite(minutes)?
      '시연 시작 '+(minutes<0?'전날 ':'')+time.toISOString().slice(11,16)+' · 마감 20분 전':'마감 20분 전부터 시연 시작');
  }
  function validateTitle() {
    $('rehearsalTitle').setCustomValidity($('rehearsalTitle').value.trim()?'':'일정 제목을 입력하세요.');
  }
  $('rehearsalTitle').oninput=validateTitle;
  $('rehearsalDue').oninput=updateStartTime;
  function askRehearsal(leave) {
    if(rehearsalBlock(snapshot)) return;
    const repeat=!!snapshot.rehearsal_active;
    rehearsalDialog.dataset.action=leave?'leave':repeat?'repeat':'enter';
    $('rehearsalFields').hidden=$('rehearsalFields').disabled=leave;
    if(!leave) {
      $('rehearsalTitle').value=(repeat && snapshot.rehearsal_title) || '보고서 제출';
      $('rehearsalDue').value=(repeat && snapshot.rehearsal_due) || '13:00';
      updateStartTime();
      validateTitle();
    }
    write('rehearsalHeading',leave?'알림 시연 종료':repeat?'일정 다시 등록':'알림 시연');
    write('rehearsalDetail',leave?'임시 일정을 지우고 계정 일정과 실제 시각으로 돌아갑니다.':
      repeat?'임시 일정을 교체하고 알림 기록과 시연 시각을 초기화합니다.':
      '이 창에서만 임시 일정과 시연 시각을 사용합니다. 계정 일정은 변경되지 않습니다.');
    write('rehearsalScope',leave?'자동 알림은 꺼집니다.':
      (snapshot.memory_enabled?'새 대화는 연결한 계정에 저장됩니다.\n':'')+
      '등록하면 자동 알림이 꺼집니다. 다시 켜면 실제 계정의 알림 허용 시간이 적용됩니다.');
    write('confirmRehearsal',leave?'종료':repeat?'다시 등록':'시연 시작');
    rehearsalDialog.showModal();
  }
  $('resetRehearsal').onclick=()=>askRehearsal(false);
  $('leaveRehearsal').onclick=()=>askRehearsal(true);
  $('cancelRehearsal').onclick=()=>rehearsalDialog.close();
  $('rehearsalForm').onsubmit=e=>{
    e.preventDefault();
    switchRehearsal(rehearsalDialog.dataset.action==='leave');
  };
  // Keep Space, Escape and filming shortcuts inside the open confirmation.
  document.addEventListener('keydown',event=>{
    if(rehearsalDialog.open) event.stopPropagation();
  },true);
  function renderRehearsal(s,online) {
    const active=!!s.rehearsal_active;
    if(revision!==s.rehearsal_revision || !online) {
      revision=s.rehearsal_revision;
      recent=null;
      lastNotice='';
      pendingReset=false;
      clearTimeout(resetTimer);
      $('rehearsalNotice').hidden=true;
    }
    const block=rehearsalBlock(s);
    if(rehearsalDialog.open && (block || active!==(rehearsalDialog.dataset.action!=='enter'))) rehearsalDialog.close();
    const action=active?'일정 다시 등록':'알림 시연';
    label('resetRehearsal',action);
    $('resetRehearsal').setAttribute('aria-label',action);
    $('resetRehearsal').disabled=!!block;
    $('resetRehearsal').title=block || action;
    $('leaveRehearsal').disabled=!!block;
    $('leaveRehearsal').title=block;
    $('rehearsalMode').hidden=$('rehearsalSettings').hidden=!active;
    write('rehearsalMode',s.rehearsal_clock?'시연 시각 '+s.rehearsal_clock:'알림 시연');
    write('rehearsalInfo',[s.rehearsal_title,s.rehearsal_due].filter(Boolean).join(' · '));
    if(active) $('frequency').disabled=true;
    if(!s.memory_enabled) write('memoryStatus','기존 기억 사용 · 새 대화 저장 안 함');
    else if(!memory[s.memory_status]) write('memoryStatus','새 대화를 연결한 계정에 저장합니다.');
    const notice=online?(s.rehearsal_busy?'시연 설정 변경 중':s.rehearsal_notice || ''):'';
    if(lastNotice!==notice) {
      lastNotice=notice;
      clearTimeout(noticeTimer);
      show('rehearsalNotice',notice);
      if(notice && !s.rehearsal_busy) noticeTimer=setTimeout(()=>{$('rehearsalNotice').hidden=true},2800);
    }
  }
  function caption(id,text,placeholder) {
    const el = $(id);
    el.classList.toggle('pending',!text);
    const value = text || placeholder;
    if(el.textContent!==value) {
      el.textContent = value;
      el.scrollTop = el.scrollHeight;
    }
  }
  function renderCaptions(s,online) {
    const wake = online && s.studio_wake;
    $('wakeResult').hidden = !wake;
    $('recognized').hidden = !s.studio_match;
    write('wakeTranscript', wake || '');
    $('clearCaptions').disabled = !online || !(wake || s.studio_user || s.studio_assistant);
    caption('userText',online && s.studio_user, online && s.mode==='listening' ? '듣는 중…' : '발화 대기');
    caption('assistantText',online && s.studio_assistant, online && s.mode==='thinking' ? '답변 준비 중…' : '응답 대기');
  }

  // Only one request can be in flight. The browser never opens a second camera.
  const video = $('cameraFeed'), glow = $('ambient');
  let polling=false, generation=0, lastFrame=0, busy=false;
  function hideVideo() {
    video.hidden=glow.hidden=$('sensorBar').hidden=true;
    $('cameraPlaceholder').hidden=false;
    for(const canvas of [video,glow]) canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
  }
  async function refreshFrame(){
    if(!polling||document.hidden) return;
    if(lastFrame && performance.now()-lastFrame>1500) {
      lastFrame=0;
      hideVideo();
      label('powerCamera','영상 대기 중');
    }
    if(busy) return;
    busy=true;
    const ticket=generation;
    let frame;
    try{
      const response=await fetch('/studio-preview.jpg',{cache:'no-store',signal:AbortSignal.timeout(1800)});
      if(!response.ok) return;
      frame=await createImageBitmap(await response.blob());
      if(ticket!==generation||!polling||document.hidden) return;
      for(const canvas of [video,glow]){
        canvas.getContext('2d').drawImage(frame,0,0,canvas.width,canvas.height);
        canvas.hidden=false;
      }
      lastFrame=performance.now();
      $('cameraPlaceholder').hidden=true;
      $('sensorBar').hidden=false;
    } catch { /* Transient camera gaps are cleared by the freshness check above. */ }
    finally {frame?.close();busy=false}
  }
  setInterval(refreshFrame,100);
  function stream(enabled) {
    if(enabled===polling) return;
    generation++;
    polling=enabled;
    lastFrame=0;
    if(enabled) refreshFrame();
    else hideVideo();
  }
  document.addEventListener('visibilitychange',()=>{if(document.hidden) stream(false);else render()});
  function renderCamera(s,online) {
    const on = online && s.camera_enabled;
    const valid = on && !['error','starting','off','stale'].includes(s.gesture);
    stream(Boolean(valid && !document.hidden));
    const failed = on && ['stale','error'].includes(s.gesture);
    $('powerCamera').disabled = !online || !s.configured || Boolean(on && !failed);
    label('powerCamera',!on?'카메라 켜기':failed?gesture[s.gesture]+' · 끄기':valid?'영상 대기 중':'카메라 연결 중');
    $('people').hidden=!Number.isInteger(s.studio_people);
    label('people',s.studio_people+'명');
    $('motionDetected').hidden=s.pir!=='motion';
    const progress = Math.min(1, Math.max(0, s.studio_stop_progress || 0));
    const stopped = s.studio_stop_applied || s.studio_stop;
    const hand = s.studio_stop_applied?'중단 신호 전달':s.studio_stop?'STOP 감지':
      progress>0 || s.gesture==='open' ? '손바닥 '+Math.round(100*progress)+'%' :
      s.studio_hand?'손 감지':'손동작 대기';
    $('palm').dataset.state = stopped?'stopped':s.studio_hand?'hand':'idle';
    $('palm').querySelector('i').style.width = (stopped?100:100*progress)+'%';
    label('palm',hand);
    if(s.studio_hold_seconds) $('palm').title = '손바닥 유지 기준 '+s.studio_hold_seconds+'초';
    const collecting = s.scene_status==='collecting';
    const count = s.scene_progress?.count || 0;
    $('captureStage').hidden = !on || !(collecting || s.scene_status==='analyzing');
    label('captureStage',collecting?'사진 수집 '+count+' / 3':'VLM 분석 중');
    $('captureStage').querySelectorAll('i').forEach((node,i)=>node.classList.toggle('taken',!collecting || count>i));
  }

  const intents = {CONTINUING_ACTIVITY:'활동 지속',ENDING_ACTIVITY:'활동 마무리',TAKING_BREAK:'휴식 전환',
    RESTING:'휴식 중',RESUMING_ACTIVITY:'활동 재개',UNKNOWN:'판단 유보'};
  let recent=null;
  function renderScene(s,online) {
    const on = online && s.camera_enabled;
    const status = s.scene_status;
    const active = ['connecting','listening','thinking','speaking','saving'].includes(s.mode);
    if(!on || status==='collecting' || status==='error' || (!active && status!=='complete')) recent=null;
    if(on && status==='complete' && s.scene_observation) {
      recent={scene_observation:s.scene_observation,scene_judgement:s.scene_judgement,
              studio_intent:s.studio_intent,studio_evidence:s.studio_evidence};
    }
    // A new conversation invalidates live eligibility. Label its last observation
    // as history and never translate a camera score into a sent notification.
    const historical = on && active && recent && status!=='complete';
    const result = historical ? recent : s;
    const verdict = result.scene_judgement || {};
    const complete = on && (status==='complete' || historical);
    const scored = complete && Number.isFinite(verdict.score);
    const expired = verdict.reason==='최신 관측 필요';
    const threshold = online && Number.isFinite(verdict.threshold) ? verdict.threshold : null;
    const hint = {collecting:'사진 수집 중',analyzing:'VLM 분석 중',draining:'이전 분석 종료 대기',
      error:'분석 실패',cancelled:'분석 대기'};
    let decision = on ? (hint[status] || '분석 대기') : '대기';
    let observation = !online?'앱 연결 중':!on?'카메라 꺼짐':
      status==='error' || status==='draining' ? s.scene_notice :
      status==='analyzing' ? '사진 3장 분석 중' :
      status==='collecting' ? '0초 · 5초 · 10초' :
      s.auto_enabled ? s.proactive : '장면 분석 시 사진 3장 전송 · 10초';
    let activity='';
    if(complete) {
      observation = [result.scene_observation, result.studio_evidence].filter(Boolean).join(' · ') || result.scene_notice;
      activity = [intents[result.studio_intent], {CASUAL:'일상·여가',FOCUSED:'집중 중',UNKNOWN:'활동 미확인'}[verdict.attention]].filter(Boolean).join(' · ');
      decision = expired ? '재분석 필요' : verdict.action_ready ? '장면 조건 충족' :
        '보류' + (verdict.reason && !activity.includes(verdict.reason) ? ' · '+verdict.reason : '');
    }
    write('observationType',historical || complete && expired ? '직전 분석' : '행동 인식');
    write('activity',activity);
    write('decision',decision);
    $('decision').dataset.result = complete && !expired ? (verdict.action_ready?'yes':'hold') : 'wait';
    write('observation',observation || '분석 대기');
    $('observation').title = observation || '';
    write('score',scored?verdict.score.toFixed(2):'—');
    write('threshold','기준 '+(threshold===null?'—':threshold.toFixed(2)));
    $('meter').querySelector('i').style.width=(scored?verdict.score*100:0)+'%';
    $('meter').querySelector('em').hidden=threshold===null;
    $('meter').querySelector('em').style.left=threshold*100+'%';
    const auto = on && s.auto_enabled;
    const rehearsal=online && s.rehearsal_active;
    const planned = rehearsal ? s.rehearsal_title : auto && s.studio_task;
    const due = !planned ? '' : rehearsal ? s.rehearsal_due || '' :
      [(s.studio_due_date||'').slice(5).replace('-','/'), (s.studio_due_time||'').slice(0,5)].filter(Boolean).join(' ');
    write('due',due);
    $('due').hidden=!due;
    write('pending',planned || (auto?'':'자동 알림 꺼짐'));
    $('pending').title=planned||'';
    $('pending').classList.toggle('pending',!planned);
    write('policy',rehearsal && s.rehearsal_delivered?'전달 완료':auto?s.proactive||'일정 확인 중':planned?'자동 알림 꺼짐':'');
    $('policy').title=$('policy').textContent;
  }
  window.renderStudio=(s,online)=>{
    renderRehearsal(s,online);
    $('reminders').disabled=$('auto').disabled;
    $('reminders').setAttribute('aria-checked',String(Boolean(online&&s.auto_enabled)));
    $('analyze').disabled=$('scene').disabled;
    label('analyze',$('scene').textContent);
    if(online && s.mode==='listening') write('phase','듣는 중');
    renderCamera(s,online);
    renderScene(s,online);
    renderCaptions(s,online);
  };
  render();
})();
