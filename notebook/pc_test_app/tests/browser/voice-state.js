export const realtimeVoices=['alloy','ash','ballad','coral','echo','sage','shimmer','verse','marin','cedar'];
export const liveVoices=['alloy','ash','ballad','beacon','bossa','brise','calandria','cedar','cinder','compas','coral','delta',
  'destello','echo','flitz','gleam','halo','harema','hornero','juni','luciernaga','marin','meridian','nira','noeul','nuri',
  'pearl','quartz','ripple','sage','shida','shimmer','sillage','stone','tempo','verse','vesper','willow'];

// Upgrade legacy synthetic fixtures only; explicitly supplied profile contracts remain untouched.
export function withVoices(state) {
  return {conversation_schema:2,conversation_voice_schema:1,conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1',
    realtime_builtin_voices:realtimeVoices,live_builtin_voices:liveVoices,prompt_voice_busy:false,
    prompt_voice_library_available:true,conversation_voice_error:state.tts_settings_error||'',...state,
    conversation_voices:state.conversation_voices??{
      realtime:{kind:state.output==='realtime_audio'?'builtin':'cloned_tts',builtin_voice:'marin',
        tts_model:state.custom_voice_selection?.tts_model||state.tts_model||'cosyvoice',selection:state.custom_voice_selection??null},
      live:{kind:'builtin',builtin_voice:state.live_voice??'noeul',prompt_voice_id:null,
        tts_model:state.custom_voice_selection?.tts_model||state.tts_model||'cosyvoice',selection:state.custom_voice_selection??null}
    }};
}
