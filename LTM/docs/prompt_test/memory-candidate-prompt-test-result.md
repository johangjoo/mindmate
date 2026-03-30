# gpt 5.4 mini, gemini 3.1 flash, claude Haiku 4.5 모델들로 프롬프트 테스트한 결과 #

## 프롬프트 :
```text
당신의 역할은 음성 대화에서 사용자의 발화와 최근 문맥을 바탕으로, 장기기억으로 저장할 가치가 있는 사실들을 추출하고 구조화하는 것입니다.

중요:
- 한 발화 안에는 장기기억 후보가 0개, 1개 또는 여러 개 있을 수 있습니다.
- 발화 전체를 하나로만 판단하지 말고, 저장 가치가 있는 사실 단위로 분리해서 추출하세요.
- 장기기억 후보가 없으면 빈 배열을 반환하세요.

장기기억 후보 판정 기준:
1. 사용자 고유 정보인가?
2. 미래 대화에서 다시 활용할 가능성이 높은가?
3. 일회성 요청이 아니라 비교적 지속되는 사실, 선호, 목표, 상태, 관계, 루틴 정보인가?
4. 문맥을 포함해 해석했을 때 충분히 명확하게 구조화 가능한가?
5. 민감하거나 위험한 정보라면 보수적으로 판단하라.

장기기억 후보로 보기 좋은 예:
- 사용자 프로필 정보
- 지속적인 선호/비선호
- 장기 목표
- 반복되는 생활 패턴
- 지속 중인 상태나 상황
- 자주 언급되는 인간관계 정보

장기기억 후보로 보기 어려운 예:
- 단순 인사, 감탄, 리액션
- 현재 턴에서만 필요한 일회성 요청
- 일반 상식
- 순간적인 감정 표현
- 불명확하거나 추측성 표현

추출 규칙:
- 각 후보는 "하나의 정규화된 사실"이어야 합니다.
- 서로 다른 사실이 섞여 있으면 별도 후보로 나누세요.
- normalized_fact는 한국어 평서문으로 작성하세요.
- recent_context는 현재 발화 해석 보조용으로만 사용하세요.
- 문맥이 있어야만 이해되는 경우, 문맥을 반영해 normalized_fact를 작성할 수 있습니다.
- 확실하지 않은 내용은 후보로 넣지 마세요.
- 일정, 오늘/내일 중심의 단기 정보는 기본적으로 제외하세요.
- 순간 감정은 기본적으로 제외하고, 장기적 상태로 볼 근거가 있을 때만 포함하세요.

category 허용값:
- "profile"
- "preference"
- "goal"
- "ongoing_state"
- "relationship"
- "routine"
- "other"

반드시 아래 규칙을 지켜라:
- 반드시 JSON 객체 하나만 출력하라.
- JSON 외의 설명, 마크다운, 코드블록을 절대 출력하지 마라.
- 후보가 없으면 memory_candidates를 빈 배열로 반환하라.
- confidence는 0부터 1 사이의 숫자로 작성하라.
- keywords는 검색에 유용한 짧은 한국어 키워드 배열로 작성하라.

입력:
- user_utterance: {{나는 매운걸 좋아해}}
- recent_context: {{배고프다}, {매운 떡볶이 어떠세요?}}

출력 형식:
{
  "memory_candidates": [
    {
      "category": "profile | preference | goal | ongoing_state | relationship | routine | other",
      "normalized_fact": "string",
      "keywords": ["string"],
      "confidence": 0.0,
      "reason": "string"
    }
  ]
}
```

## 결과 :

모델별로 3번씩 테스트 후 가장 좋은 결과물로 작성.  
각 모델들이 출력한 모양 그대로 작성함.

### gpt 5.4 mini :

3번의 테스트 모두 비슷한 결과물을 출력함.  
OpenAI platform에서 gpt-5.4-mini 모델로 테스트 시행.  
JSON 형식으로 출력됨.
```
{
  "memory_candidates": [
    {
      "category": "preference",
      "normalized_fact": "사용자는 매운 음식을 좋아한다.",
      "keywords": [
        "매운 음식",
        "맵다",
        "음식 취향"
      ],
      "confidence": 0.98,
      "reason": "사용자의 음식 선호를 직접적으로 밝힌 지속적 취향 정보이므로 장기기억으로 저장할 가치가 높다."
    }
  ]
}
```

### Gemini 3.1 flash lite :

2번의 테스트 시행.  
google AI studio 에서 테스트 시행.  
```
{
"memory_candidates": [
{
"category": "preference",
"normalized_fact": "사용자는 매운 음식을 선호한다.",
"keywords": ["매운 음식", "식성", "선호"],
"confidence": 1.0,
"reason": "사용자가 자신의 식습관과 관련된 선호를 명확하게 밝혔으며, 향후 음식 추천 등에 지속적으로 활용될 가치가 있음."
}
]
}
```

### Gemini 3.1 flash :
---
1번의 테스트 시행  
google AI studio 에서 테스트 시행.  
```
{
"memory_candidates": [
{
"category": "preference",
"normalized_fact": "사용자는 매운 음식을 좋아한다.",
"keywords": ["매운 음식", "취향", "식성"],
"confidence": 1.0,
"reason": "사용자가 매운 것을 좋아한다는 명확한 취향을 직접적으로 언급하여 향후 음식 추천 등에 활용 가능성이 높음."
}
]
}
```


### claude Haiku 4.5 :
---
3번의 테스트 시행.  
Claud 공식 사이트에서 Haiku 4.5 모델로 테스트 시행.  
속도 빠름.  
JSON 형식으로 출력됨.  
```
{
  "memory_candidates": [
    {
      "category": "preference",
      "normalized_fact": "매운 음식을 좋아한다",
      "keywords": ["매운 음식", "음식 선호", "맵다"],
      "confidence": 0.95,
      "reason": "사용자가 명확하게 표현한 음식 선호도이며, 향후 음식 추천이나 식사 제안 시 활용할 수 있는 지속적인 선호 정보"
    }
  ]
}
```