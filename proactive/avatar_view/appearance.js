import * as THREE from 'three';

// 원본 VRM은 보존한다. 조명과 재질의 화면 표현만 조정한다.
export function lightPortrait(scene, settings) {
  scene.add(new THREE.HemisphereLight(0xfff3ec, 0x50465f, settings.ambient_intensity));
  const key = new THREE.DirectionalLight(0xffefdf, settings.key_intensity);
  key.position.set(-1.5, 1.7, 2.5);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0xd4c4ff, settings.rim_intensity);
  rim.position.set(1.3, 1.8, -1.4);
  scene.add(rim);
}

export function stylePortrait(vrm, settings) {
  const visited = new Set();
  const hidden = settings.hidden_material_patterns.map(pattern => new RegExp(pattern));
  vrm.scene.traverse(object => {
    if (!object.isMesh) return;
    for (const material of [].concat(object.material)) {
      if (visited.has(material)) continue;
      visited.add(material);
      // 얼굴 모드에서는 몸·의상만 제외한다. 얼굴과 뒤쪽 머리카락은 유지한다.
      if (hidden.some(pattern => pattern.test(material.name))) material.visible = false;
      if (!material.isMToonMaterial) continue;
      const name = material.name;
      if (/SKIN|FaceMouth/.test(name)) {
        material.color.set(settings.skin_color);
        material.shadeColorFactor.set(settings.skin_shade);
      } else if (/HAIR/.test(name)) {
        material.color.set(settings.hair_color);
        material.shadeColorFactor.set(settings.hair_shade);
      }
      material.outlineColorFactor.set('#504052');
      material.outlineWidthFactor *= 0.65;
      material.needsUpdate = true;
    }
  });
}

export function portraitDistance(baseDistance, aspect) {
  // 세로 화면에서도 양쪽 머리카락이 과하게 잘리지 않도록 가로 폭을 확보한다.
  return baseDistance * Math.max(1, 0.92 / aspect);
}
