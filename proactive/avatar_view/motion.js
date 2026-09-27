// 렌더러/DOM과 분리된 시간 기반 눈·고개 제어. 모든 각도는 radians.
export const clamp = (value, limit) => Math.max(-limit, Math.min(limit, value));
const rad = degrees => degrees * Math.PI / 180;
const smooth = (current, target, dt, seconds) => current + (target-current)*(1-Math.exp(-dt/seconds));

export class AvatarMotion {
  constructor(settings) { this.settings=settings; this.eye=[0,0]; this.head=[0,0]; this.smile=0; }
  step(target, attentive, dt) {
    const s=this.settings, point=target || [0,0,1];
    const yaw=Math.atan2(point[0],point[2]), pitch=-Math.atan2(point[1],Math.hypot(point[0],point[2]));
    const desired=[clamp(yaw,rad(s.head_yaw_degrees)),clamp(pitch,rad(s.head_pitch_degrees))];
    for(let i=0;i<2;i++){
      this.eye[i]=smooth(this.eye[i],[yaw,pitch][i],dt,s.eye_response_seconds);
      this.head[i]=smooth(this.head[i],desired[i],dt,s.head_response_seconds);
    }
    this.smile=smooth(this.smile,attentive?.24:0,dt,.35);
    return {head:this.head,eye:this.eye,smile:this.smile};
  }
}
