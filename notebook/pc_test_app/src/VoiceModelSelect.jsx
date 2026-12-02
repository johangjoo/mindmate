import React from 'react';

const MODELS=[['cosyvoice','CosyVoice (기본)'],['qwen-0.6b','Qwen3-TTS 0.6B Base'],['qwen-1.7b','Qwen3-TTS 1.7B Base']];

export default function VoiceModelSelect({s,send,disabled,profile=null}) {
  const supported=MODELS.every(([id])=>s.tts_model_choices?.includes(id));
  const personal=profile?profile.kind==='cloned_tts':s.output==='cosyvoice_tts';
  const custom=!!(profile?profile.selection:s.custom_voice_selection);
  return <div data-testid="voice-model-settings">
    <label>음성 모델<select aria-label="음성 모델" value={s.tts_model||'cosyvoice'}
      disabled={disabled||!supported||!personal||s.active||s.stopping||s.checking||s.voice_library_busy||s.prompt_voice_busy}
      onChange={e=>send({type:'tts_model',model:e.target.value})}>
      {MODELS.map(([id,label])=><option key={id} value={id} disabled={custom&&id==='cosyvoice'}>{label}</option>)}
    </select></label>
    <p className="subtle">{!supported?'음성 모델 선택 업데이트 대기':!personal?'개인 음성 선택은 보관됨'
      :custom?'등록 목소리는 Qwen 전용 · 대화 종료 후 모델 변경':'모델별 음성 선택 저장'}</p>
    {custom&&personal&&<p className="subtle">CosyVoice 사용: 목소리 등록 → 기본 목소리로 복귀 후 선택</p>}
    {!profile&&s.tts_settings_error&&<p className="subtle" role="alert">{s.tts_settings_error==='save'
      ?'설정 저장 실패 · 이전 선택 유지 · 저장 권한 확인 후 다시 선택'
      :'저장된 음성 모델을 읽지 못해 CosyVoice 사용 · 다시 선택해 저장'}</p>}
  </div>;
}
