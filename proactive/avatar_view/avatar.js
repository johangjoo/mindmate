import * as THREE from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {VRMLoaderPlugin,VRMUtils} from '@pixiv/three-vrm';
import {AvatarMotion,clamp} from './motion.js';
import {lightPortrait,stylePortrait,portraitDistance} from './appearance.js';

const config=await (await fetch('/config')).json();
const token=new URLSearchParams(location.search).get('token');
const stage=document.querySelector('#stage'), status=document.querySelector('#status');
const renderer=new THREE.WebGLRenderer({alpha:true,antialias:true,powerPreference:'high-performance'});
renderer.setPixelRatio(Math.min(devicePixelRatio,config.renderer.pixel_ratio));
renderer.outputColorSpace=THREE.SRGBColorSpace;
renderer.toneMapping=THREE.ACESFilmicToneMapping; renderer.toneMappingExposure=config.renderer.exposure;
renderer.shadowMap.enabled=config.renderer.shadows;
stage.appendChild(renderer.domElement);
const scene=new THREE.Scene();
lightPortrait(scene,config.renderer);
const camera=new THREE.PerspectiveCamera(config.renderer.camera_fov,1,.05,20);
let headHeight=1.4,vrm=null,ready=false,error=null,lastMessage=0,state={},ws=null;
const motion=new AvatarMotion(config.coordinates), headPosition=new THREE.Vector3(), lookTarget=new THREE.Vector3();
const diagnostics={ready:false,fps:0,frame_ms:0,triangles:0,capabilities:{},motion:{}};
window.avatarDiagnostics=diagnostics;
function resize(){
  const width=stage.clientWidth,height=stage.clientHeight;
  renderer.setSize(width,height);camera.aspect=width/height;
  const center=headHeight+config.renderer.face_center_offset;
  camera.position.set(0,center,portraitDistance(config.renderer.camera_distance,camera.aspect));
  camera.lookAt(0,center,0);camera.updateProjectionMatrix();
  diagnostics.framing={aspect:camera.aspect,distance:camera.position.z,centerY:center};
}
new ResizeObserver(resize).observe(stage);
function report(){if(ws?.readyState===WebSocket.OPEN)ws.send(JSON.stringify({type:'renderer_status',ready:ready&&!document.hidden,fps:diagnostics.fps,error}));}
function connect(){
  ws=new WebSocket(`ws://${location.host}/ws?token=${encodeURIComponent(token)}`);
  ws.onopen=report;
  ws.onmessage=event=>{state=JSON.parse(event.data);lastMessage=performance.now();};
  ws.onclose=()=>{state={};lastMessage=0;setTimeout(connect,1000);};
}
connect();setInterval(report,500);
document.querySelector('#fullscreen').onclick=()=>document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();
document.querySelector('#calibrate').onclick=()=>{if(ws?.readyState===1)ws.send(JSON.stringify({type:'calibrate'}));};
document.querySelector('#debug').onclick=()=>window.open(`/debug?token=${encodeURIComponent(token)}`,'mindmate-debug','width=760,height=750');
document.querySelector('#quit').onclick=()=>{if(ws?.readyState===1)ws.send(JSON.stringify({type:'shutdown'}));};
window.addEventListener('beforeunload',()=>ws?.close());

try{
  const loader=new GLTFLoader();loader.register(parser=>new VRMLoaderPlugin(parser));
  const gltf=await loader.loadAsync('/model.vrm');vrm=gltf.userData.vrm;
  if(!vrm)throw Error('VRM 모델을 읽을 수 없습니다.');
  VRMUtils.rotateVRM0(vrm);
  const bones=['head','neck','leftEye','rightEye'];
  const missing=bones.filter(name=>!vrm.humanoid.getNormalizedBoneNode(name));
  for(const expression of ['blink','happy'])if(!vrm.expressionManager?.getExpression(expression))missing.push(expression);
  if(!vrm.lookAt)missing.push('lookAt');
  if(missing.length)throw Error(`필수 모델 제어 기능이 없습니다: ${missing.join(', ')}`);
  diagnostics.capabilities={bones,expressions:Object.keys(vrm.expressionManager.expressionMap),lookAt:vrm.lookAt.applier.constructor.name,model:vrm.meta.name};
  // 미소가 깜박임과 눈동자 제어를 덮어쓰지 않도록 각 채널의 소유권을 분리한다.
  for(const name of ['happy','relaxed']){
    const expression=vrm.expressionManager.getExpression(name);
    if(expression){expression.overrideBlink='none';expression.overrideLookAt='none';}
  }
  scene.add(vrm.scene);vrm.scene.traverse(object=>{if(object.isMesh){object.frustumCulled=false;object.castShadow=config.renderer.shadows;}});
  stylePortrait(vrm,config.renderer);
  const left=vrm.humanoid.getNormalizedBoneNode('leftUpperArm'),right=vrm.humanoid.getNormalizedBoneNode('rightUpperArm');
  if(left)left.rotation.z=-1.20;if(right)right.rotation.z=1.20;
  vrm.update(0);vrm.scene.updateMatrixWorld(true);
  // 모델의 키 대신 실제 두 눈 높이를 얼굴 구도의 기준으로 사용한다.
  headHeight=(vrm.humanoid.getRawBoneNode('leftEye').getWorldPosition(new THREE.Vector3()).y
    +vrm.humanoid.getRawBoneNode('rightEye').getWorldPosition(new THREE.Vector3()).y)/2;
  vrm.lookAt.autoUpdate=false;
  ready=true;diagnostics.ready=true;resize();report();
}catch(exception){
  error=String(exception);const panel=document.querySelector('#error');panel.hidden=false;
  panel.textContent=`아바타 준비 중 문제가 생겼어요. ${error}`;report();console.error(exception);
}

let previous=performance.now(),lastRender=previous,fpsStart=previous,frames=0,nextBlink=previous+2600,blinkStarted=0;
function animate(now){
  requestAnimationFrame(animate);
  const interval=1000/config.renderer.target_fps;
  if(now-lastRender<interval-.5)return;
  const dt=Math.min(.1,(now-previous)/1000);previous=now;lastRender=now;
  const tick=performance.now(),fresh=lastMessage>0&&(now-lastMessage)<config.renderer.stale_seconds*1000;
  const target=fresh?state.target:null;
  const pose=motion.step(target,!!(fresh&&state.looking),dt);
  if(vrm&&ready){
    const head=vrm.humanoid.getNormalizedBoneNode('head'),neck=vrm.humanoid.getNormalizedBoneNode('neck');
    head.rotation.set(pose.head[1]*.7,pose.head[0]*.7,0,'YXZ');
    neck.rotation.set(pose.head[1]*.3,pose.head[0]*.3,Math.sin(now*.0007)*.006,'YXZ');
    const chest=vrm.humanoid.getNormalizedBoneNode('chest');if(chest)chest.rotation.x=Math.sin(now*.0016)*.007;
    // humanoid 갱신 후 눈의 실제 월드 위치를 사용한다. 두 눈에 공통 목표를 주어 몰림을 제한한다.
    vrm.humanoid.update();vrm.scene.updateMatrixWorld(true);
    vrm.lookAt.getLookAtWorldPosition(headPosition);
    lookTarget.set(Math.sin(pose.eye[0])*.9,-Math.sin(pose.eye[1])*.9,Math.cos(pose.eye[0])*.9).add(headPosition);
    vrm.lookAt.lookAt(lookTarget);
    vrm.lookAt.yaw=clamp(vrm.lookAt.yaw,config.coordinates.eye_yaw_degrees);
    vrm.lookAt.pitch=clamp(vrm.lookAt.pitch,config.coordinates.eye_pitch_degrees);
    if(now>nextBlink&&!blinkStarted)blinkStarted=now;
    let blink=0;
    if(blinkStarted){const t=(now-blinkStarted)/160;blink=t<1?Math.sin(t*Math.PI):0;if(t>=1){blinkStarted=0;nextBlink=now+2600+Math.random()*3200;}}
    vrm.expressionManager.setValue('blink',blink);
    vrm.expressionManager.setValue('happy',Math.max(config.renderer.rest_smile,pose.smile));
    vrm.update(dt);
    diagnostics.motion={head:[...pose.head],eye:[...pose.eye],smile:pose.smile,blink,vrmEyeYaw:vrm.lookAt.yaw,vrmEyePitch:vrm.lookAt.pitch,target,fresh};
  }
  status.textContent=!ready?'만날 준비를 하고 있어요':!fresh?'잠시 연결을 기다리고 있어요':state.calibrating?'눈을 바라보며 시선을 맞추고 있어요':state.reason==='conversation'?'이야기 중에는 조용히 기다릴게요':state.looking?'눈길을 따라, 함께하는 순간':target?'반가워요. 편하게 머물러요.':'여기서 편안히 기다릴게요';
  document.querySelector('#calibration').textContent=state.calibrating?(state.calibration||'아바타의 눈을 바라봐 주세요.'):'';
  renderer.render(scene,camera);frames++;
  diagnostics.frame_ms=performance.now()-tick;diagnostics.triangles=renderer.info.render.triangles;
  if(now-fpsStart>=1000){diagnostics.fps=+(frames*1000/(now-fpsStart)).toFixed(1);frames=0;fpsStart=now;}
}
resize();requestAnimationFrame(animate);
