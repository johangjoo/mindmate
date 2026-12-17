'use strict';
const $ = id => document.getElementById(id);
const setIcon = (id, symbol) => $(id).querySelector('use').setAttribute('href','#'+symbol);
const label = (id, text) => { const el = $(id).querySelector('span'); if(el.textContent!==text) el.textContent=text; };
const show = (id, text) => { $(id).textContent=text||''; $(id).hidden=!text; };
let snapshot={}, connected=false, socket, timer, toastError='', retryDelay=500;
let activeFrames=null, readyFrames=null, requested, selection='', epoch=0, blink=false, mouth=0, failedAvatar=false;
let randomState=191;
const random = () => (randomState=randomState*16807%2147483647)/2147483647;
for(const area of ['sky','fireflies']){
  const region=document.querySelector('.'+area), stars=area==='sky';
  for(let i=0; i<(stars ? 142 : 36); i++){
    const node=document.createElement('i');
    const size=stars ? (i%16===0 ? 3 : random()*1.55+.55) : 1.75+random()*2;
    if(stars && size===3) node.className='big';
    const x=stars ? random()*100 : (i%2===0? 2+random()*29:69+random()*29);
    const y=stars?random()*46:58+random()*36;
    if(stars&&y<11&&(x<22||x>74))continue;
    Object.assign(node.style,{left:x+'%',top:y+'%',
      width:size+'px', height:size+'px', animationDelay:-random()*12+'s',animationDuration:(random()*5+3)+'s'});
    region.append(node);
  }
}
function sprite(){
  const speaking=snapshot.mode==='speaking' && connected;
  const key=speaking?(mouth%2 ? 'talk_1':'talk_2'):'idle';
  const file=speaking?(mouth%2?'talk1':'talk2'):(blink?'blink':'idle');
  const src=activeFrames ? activeFrames[key] : '/assets/characters/study/'+file+'.svg';
  const el=$('sprite');
  el.toggleAttribute('data-custom',!!activeFrames);
  if(el.getAttribute('src')!==src) el.src=src;
}
function applyFrames(){
  if(readyFrames && snapshot.mode==='idle'){
    activeFrames=readyFrames.value;
    readyFrames=null;
    sprite();
  }
}
const motion=matchMedia('(prefers-reduced-motion: reduce)');
setInterval(()=>{ if(!motion.matches && !document.hidden && snapshot.mode==='speaking'){ mouth++; sprite(); } },225);
setInterval(()=>{ if(!activeFrames && !motion.matches && !document.hidden && snapshot.mode==='idle'){
  blink=true; sprite(); setTimeout(()=>{blink=false;sprite()},145);
}},3790);
function frameImage(url){
  const img=new Image();
  if(!/^\/avatar\/[a-f0-9]{64}\/[a-f0-9]{32}\/(idle|talk_1|talk_2)\.png\?v=[a-f0-9]{64}$/.test(url)) throw new Error();
  img.src=url;
  return img.decode().then(()=>{ if(img.naturalWidth!==768||img.naturalHeight!==768) throw new Error(); });
}
async function syncAvatar(s){
  if(!s.avatar_scope || !Number.isInteger(s.avatar_selection_version)) return;
  const key=s.avatar_scope+':'+s.avatar_selection_version;
  if(selection===key) return;
  const ticket=++epoch;
  selection=key;
  readyFrames=null;
  clearTimeout(requested);
  try{
    const frames=s.avatar?.frames || null;
    if(frames) await Promise.all(['idle','talk_1','talk_2'].map(k=>frameImage(frames[k])));
    if(epoch!==ticket) return;
    failedAvatar=false;
    readyFrames={value:frames};
    applyFrames(); render();
  }catch{
    if(epoch!==ticket) return;
    failedAvatar=true;
    requested=setTimeout(()=>{selection='';syncAvatar(snapshot)},8000);
    render();
  }
}
const status={connecting:'연결 중',listening:'듣고 있어요',thinking:'답변 준비 중',speaking:'말하는 중',saving:'기억 저장 중',error:'연결 실패'};
const gesture={starting:'카메라 연결 중',ready:'손동작 대기',stale:'영상 지연',hand:'손 감지',open:'손바닥 감지',stop:'중단 신호 감지',error:'카메라 연결 실패'};
const memory={saving:'저장 중',busy:'기억 정리 중',saved:'기억 정리 완료',raw_saved:'대화 저장 완료',error:'저장 확인 필요',waiting:'대화 저장 완료'};
function updateSettings(s,ok,idle){
  const camera=!!s.camera_enabled;
  const video=camera && ['ready','hand','open','stop'].includes(s.gesture);
  $('setupBox').hidden=!s.setup_error;
  $('setupError').textContent=s.setup_error||'';
  $('account').textContent=connected?(s.account_status||'확인 전'):'연결 끊김';
  $('avatarInfo').textContent=failedAvatar?'이미지 확인 필요':s.avatar_status==='error'?'동기화 실패':readyFrames?'대화 종료 후 변경':activeFrames?'모바일 선택':s.avatar_status==='loading'?'불러오는 중':'기본';
  $('voice').textContent=({voxcpm2:'VoxCPM2','qwen-1.7b':'Qwen3-TTS 1.7B','qwen-0.6b':'Qwen3-TTS 0.6B',cosyvoice:'CosyVoice'})[s.tts_model] || s.tts_model || s.tts_status || '확인 중';
  $('language').disabled=!ok||!s.language_ready;
  $('language').value=s.response_language||'ko';
  show('languageStatus',s.language_notice);
  $('memory').disabled=!ok||!idle;
  $('memory').checked=!!s.memory_enabled;
  const pending=Number.isInteger(s.memory_pending_count)?' · 정리 대기 '+s.memory_pending_count+'회':'';
  $('memoryStatus').textContent=s.memory_enabled?((memory[s.memory_status]||'원문은 매회 저장 · 기억은 5회마다 정리')+pending):'새 대화 원문을 저장하지 않습니다.';
  $('wakeLabel').textContent=s.wake_label || '마인드메이트야';
  show('wakeModel',s.wake_enabled&&s.wake_status==='ready'&&s.wake_model?'인식 모델 · '+s.wake_model:'');
  $('wakeSwitch').checked=!!s.wake_enabled;
  $('wakeCheck').disabled=!ok||(!s.wake_testing&&(!idle||!s.wake_enabled||s.wake_status!=='ready'));
  $('wakeCheck').textContent=s.wake_testing?'호출어 확인 종료':'호출어 확인';
  $('camSwitch').checked=camera;
  $('wakeSwitch').disabled=$('camSwitch').disabled=!ok;
  $('cameraIndex').disabled=camera||!ok;
  $('preview').hidden=!camera;
  label('preview',gesture[s.gesture]||'연결 중');
  $('auto').checked=!!s.auto_enabled;
  const busy=['collecting','analyzing','draining'].includes(s.scene_status);
  $('auto').disabled=!ok||(!s.auto_enabled&&(!idle||!s.presence_available||!video||busy));
  show('autoStatus',s.auto_enabled?(s.proactive||'일정 확인 중'):!s.presence_available?'인원 감지 모델이 필요합니다.':!camera?'손동작 감지를 켜면 사용할 수 있습니다.':'');
  $('frequency').disabled=!ok||!idle||busy||(s.auto_enabled&&!Number.isInteger(s.frequency_settings_version));
  $('frequency').value=s.proactive_frequency||'high';
  $('scene').disabled=!ok||!idle||!video||busy;
  $('scene').textContent=s.scene_status==='collecting'?'사진 수집 중 · '+(s.scene_progress?.count||0)+'/3':busy?'분석 중':'장면 분석';
  show('sceneStatus',s.scene_status==='complete'?s.scene_observation:s.scene_notice);
}
function render(){
  const s=snapshot, ok=connected&&s.configured, idle=s.mode==='idle', setup=connected&&!!s.setup_error;
  const online=ok&&s.account_ready&&!!s.tts_model&&s.language_ready;
  const net=$('network');
  net.textContent=!connected?'연결 중':setup?'설정 필요':online?'연결됨':(s.account_status==='연결 실패'||s.tts_status==='연결 실패')?'연결 확인 필요':'연결 중';
  net.classList.toggle('online',online);
  const ending=s.mode==='saving', talking=!idle&&!ending&&s.mode!=='error';
  $('home').dataset.mode=connected?s.mode:'idle';
  $('phase').textContent=!connected?'앱 연결 중':setup?'전시 계정 연결 필요':idle?(
    s.wake_testing?'호출어 확인 중':s.wake_enabled?({ready:'“'+(s.wake_label||'마인드메이트야')+'” 호출 대기 중',loading:'호출어 준비 중',error:'호출어 감지 실패'}[s.wake_status]||'대화 대기 중'):'대화 대기 중'
  ):status[s.mode]||'연결 중';
  $('talk').disabled=!setup&&(!ok||ending||!!s.wake_testing);
  $('talk').classList.toggle('end',talking&&!setup);
  setIcon('talk',setup?'gear':talking?'end':'mic');
  label('talk',setup?'설정 열기':ending?'저장 중':talking?'대화 종료':'대화 시작');
  for(const [id,enabled] of [['wake',s.wake_enabled],['camera',s.camera_enabled]]){
    $(id).setAttribute('aria-pressed',String(!!enabled));
    $(id).disabled=!ok;
  }
  $('wake').title=s.wake_enabled?'호출어 끄기':'“'+(s.wake_label||'마인드메이트야')+'” 호출어 켜기 · 대기 중 마이크 사용';
  $('camera').title=s.camera_enabled?'카메라 끄기':'손동작 감지 켜기 · 웹캠 사용';
  const stoppable=ok&&s.mode==='speaking';
  $('camera').hidden=stoppable;
  $('interrupt').hidden=!stoppable;
  $('handState').hidden=!s.camera_enabled||!connected;
  $('handState').classList.toggle('on', ['open','stop'].includes(s.gesture));
  label('handState',gesture[s.gesture]||'카메라 대기');
  const issue=toastError||s.notice||'';
  $('toast').hidden=!issue||$('drawer').open;
  label('toast', issue);
  show('settingsError',issue);
  applyFrames();sprite();
  updateSettings(s,ok,idle);
  window.renderStudio?.(s,connected);
}
function send(type, fields={}){
  if(socket?.readyState===WebSocket.OPEN){
    toastError='';
    socket.send(JSON.stringify({type,...fields}));
  }
}
function connect(){
  const ws=socket=new WebSocket('ws://'+location.host+'/ws');
  ws.onmessage=event=>{
    if(ws!==socket) return;
    const s=JSON.parse(event.data);
    if(s.type==='state'){
      snapshot=s;
      connected=true; retryDelay=500;
      syncAvatar(s);
    } else if(s.type==='error') toastError=s.message;
    render();
  };
  ws.onclose=()=>{
    if(ws!==socket) return;
    connected=false;
    render();
    clearTimeout(timer);
    timer=setTimeout(connect,retryDelay);
    retryDelay=Math.min(3500,retryDelay*1.5);
  };
}
function openSettings(){
  $('drawer').showModal();
  render();
  refreshPreview();
}
function refreshPreview(){
  const img=$('preview').querySelector('img');
  if($('drawer').open&&connected&&snapshot.camera_enabled&&!['starting','error','stale'].includes(snapshot.gesture)&&!document.hidden){
    if(img.complete) img.src='/preview.jpg?t='+Date.now();
  }else if(img.hasAttribute('src')) img.removeAttribute('src');
}
setInterval(refreshPreview,350);
$('drawer').onclose=()=>{refreshPreview();toastError='';render()};
$('drawer').onclick=e=>{if(e.target===$('drawer')&&e.clientX<$('drawer').getBoundingClientRect().left)$('drawer').close()};
$('settings').onclick=openSettings;
$('done').onclick=()=>$('drawer').close();
$('toast').querySelector('button').onclick=()=>{send('dismiss');$('toast').hidden=true};
$('retry').onclick=()=>send('setup_check');
$('talk').onclick=()=>snapshot.setup_error?openSettings():send(['idle','error'].includes(snapshot.mode)?'start':'end');
$('wake').onclick=()=>send('wake',{enabled:!snapshot.wake_enabled});
$('wakeSwitch').onchange=e=>send('wake',{enabled:e.target.checked});
$('wakeCheck').onclick=()=>send('wake_check',{enabled:!snapshot.wake_testing});
function camera(enabled){ send('camera',{enabled,index:Number($('cameraIndex').value)}) }
$('camera').onclick=()=>camera(!snapshot.camera_enabled);
$('camSwitch').onchange=e=>camera(e.target.checked);
$('interrupt').onclick=()=>send('stop');
$('memory').onchange=e=>send('set_memory_enabled',{enabled:e.target.checked});
$('auto').onchange=e=>send('auto',{enabled:e.target.checked});
$('frequency').onchange=e=>send('set_proactive_frequency',{frequency:e.target.value,settings_version:snapshot.frequency_settings_version});
$('language').onchange=e=>send('set_response_language',{language:e.target.value,version:snapshot.language_version});
$('scene').onclick=()=>send('request_scene_analysis');
$('fullscreen').onclick=async()=>{
  try{ if(document.fullscreenElement) await document.exitFullscreen(); else await document.documentElement.requestFullscreen() }
  catch{toastError='전체 화면 전환 실패 · F11 키를 눌러 주세요.';render()}
};
document.onfullscreenchange=()=>{
  const full=!!document.fullscreenElement;
  setIcon('fullscreen',full?'shrink':'expand');
  $('fullscreen').title=full?'전체 화면 종료 (F)':'전체 화면 (F)';
  $('fullscreen').setAttribute('aria-label',full?'전체 화면 종료':'전체 화면');
};
document.addEventListener('keydown',e=>{
  if(e.repeat||e.ctrlKey||e.metaKey||e.altKey||$('drawer').open) return;
  if(e.code==='KeyF'){e.preventDefault();$('fullscreen').click()}
  if(e.code==='Space'&&(!document.activeElement.matches('button:focus-visible')||!$('interrupt').hidden)){
    e.preventDefault();
    if(!$('interrupt').hidden) $('interrupt').click();
    else if(snapshot.mode==='idle'&&snapshot.configured) $('talk').click();
  }
  if(e.code==='Escape'&&!document.fullscreenElement&&['speaking','listening','thinking','connecting'].includes(snapshot.mode)){
    e.preventDefault(); send('end');
  }
});
render();
connect();
