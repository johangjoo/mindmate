# 제3자 구성요소와 출처

이 문서는 저장소에서 확인한 파일의 출처를 정리한다. 프로젝트 전체에 새 라이선스를 부여하지 않는다. 프로젝트 소유자는 공개 전에 자체 코드/기여물의 배포 라이선스를 결정해야 한다. 현재 루트 LICENSE는 없다.

| 구성요소 | 저장소 근거 | 처리 |
|---|---|---|
| Qwen3-VL-4B-Instruct | [공식 모델 배포](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct), 로컬 모델 revision 기록 | 가중치/토크나이저 캐시는 Git 제외. 해당 revision 배포 조건 별도 확인 |
| 기존 MobileNet-SSD | [model_manifest.json](proactive_v1/model_manifest.json)의 URL/해시 | 가중치 Git 제외, 소스 manifest 유지 |
| 선택적 자세·환경음 모델 | `proactive_v1/model_manifest.json`, `requirements-perception.txt` | 로컬 가중치/캐시 Git 제외. 각 upstream의 조건은 별도 적용 |

3D 아바타·VRM·브라우저 vendor 자산은 현재 배포에서 제거했다. 사용자 얼굴·목소리·실제 행동 영상은 공개 후보에 포함하지 않는다.

Python 패키지 원본과 가상환경은 배포하지 않고 의존성 명세로 참조한다. 각 패키지의 라이선스는 패키지 자체에 따른다.
