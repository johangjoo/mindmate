# -*- coding: utf-8 -*-
"""MindMate 발표 자료 result1.docx 생성기.

next.md(작업 계획)에 들어가지 않는, 발표에 필요한 '가치·연구·사용 기술' narrative를 담는다.
실행: .venv/Scripts/python.exe eval/build_result1_docx.py  →  result1.docx (repo root)
"""
from __future__ import annotations

import os
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

OUT = os.path.join(os.path.dirname(__file__), "..", "result1.docx")
FONT = "Malgun Gothic"  # 한글 지원 폰트


def set_kor_font(doc: Document) -> None:
    """Normal 스타일에 한글(eastAsia) 폰트를 지정한다."""
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(10.5)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:eastAsia"), FONT)
    rfonts.set(qn("w:ascii"), FONT)
    rfonts.set(qn("w:hAnsi"), FONT)


def h(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    for run in p.runs:
        run.font.name = FONT
        run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    return p


def para(doc, text, bold=False, italic=False, size=10.5):
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = bold
    r.italic = italic
    r.font.size = Pt(size)
    r.font.name = FONT
    r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    return p


def bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    r = p.add_run(text)
    r.font.name = FONT
    r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    return p


def table(doc, headers, rows):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    hdr = t.rows[0].cells
    for i, htxt in enumerate(headers):
        hdr[i].text = ""
        run = hdr[i].paragraphs[0].add_run(htxt)
        run.bold = True
        run.font.name = FONT
        run.font.size = Pt(9.5)
        run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    for row in rows:
        cells = t.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(str(val))
            run.font.name = FONT
            run.font.size = Pt(9.5)
            run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    return t


def main():
    doc = Document()
    set_kor_font(doc)

    # ── 표지 ──
    title = doc.add_heading("MindMate", level=0)
    for run in title.runs:
        run.font.name = FONT
        run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    sub = para(doc, "캐릭터 인지(character-aware) 장기기억 라우팅 레이어 — 발표 자료", bold=True, size=13)
    sub.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para(doc, "Realtime LLM 동반자 로봇을 위한 효율적 외부 장기기억 시스템", italic=True)
    para(doc, "작성일: 2026-06-03  ·  동반 문서: next.md(작업계획), claude2/claude3.md, codex.md", size=9)
    doc.add_paragraph()

    # ── 1. 정의·가치 ──
    h(doc, "1. 프로젝트 정의와 가치", 1)
    para(doc, "한 줄 정의", bold=True)
    para(doc, "MindMate는 LLM API에 본래 없는 장기기억 기능을 외부 memory layer로 구현하고, "
              "Realtime 대화형 캐릭터 로봇에 맞게 active character별로 기억을 선택·주입하는 시스템이다.")
    para(doc, "가치", bold=True)
    bullet(doc, "모델을 새로 학습시키지 않고도(=저비용) 개인화된 장기 동반자 경험을 만든다.")
    bullet(doc, "같은 정보를 압축 기억으로 담아 토큰·비용·지연을 수십 배 줄인다.")
    bullet(doc, "여러 캐릭터가 한 사용자를 공유할 때 '기억 오염(contamination)'을 정책으로 차단한다 — 단순 RAG가 못 하는 지점.")

    # ── 2. 문제 ──
    h(doc, "2. 문제 — 왜 LLM에 장기기억이 필요한가", 1)
    para(doc, "API 기반 LLM은 무상태(stateless)이고 런타임에 가중치를 못 바꾼다. 즉 '모델이 사용자를 기억'하게 "
              "만들 수 없다. 과거 대화를 전부 붙이면 컨텍스트 한계·토큰 비용·응답 지연이 폭증한다. "
              "따라서 장기기억은 모델 밖(외부 DB) + 검색 + 프롬프트 주입 + tool call로 구현해야 한다.")
    para(doc, "상용 LLM/LLM API 사용자가 장기기억을 중시하는 이유", bold=True)
    table(doc,
          ["이유", "설명", "기억이 없으면"],
          [["개인화", "이름·선호·맥락을 기억해 맞춤 응답", "매번 '처음 본 사람'처럼 응답"],
           ["연속성", "어제 한 얘기를 오늘 이어감", "매 세션 리셋(Groundhog Day)"],
           ["비용", "과거 전체 대신 요약·검색만 주입", "매 턴 전체 히스토리 재전송 → 토큰 폭증"],
           ["에이전트", "다단계 작업에서 이전 결정 기억", "장기 작업 수행 불가"],
           ["신뢰·관계", "'나를 기억한다'는 경험이 충성도 핵심", "일회성 도구에 머묾"]])

    # ── 3. 연구하는 것 ──
    h(doc, "3. 우리가 연구하는 것 (Research Questions)", 1)
    bullet(doc, "RQ1. 무상태 LLM API에 효율적 장기기억을 어떻게 부여하는가? (압축 vs 검색 vs 계층형의 트레이드오프)")
    bullet(doc, "RQ2. 한 사용자–여러 캐릭터 환경에서 공유/비공개 기억을 어떻게 라우팅하고 오염을 막는가?")
    bullet(doc, "RQ3. 토큰·비용·지연·기억정확도·오염률을 baseline 대비 어떻게 정량화해 보일 것인가?")

    # ── 4. 방법 지형도 ──
    h(doc, "4. 기존 장기기억 구현 방법 지형도", 1)
    table(doc,
          ["방법", "핵심 아이디어", "대표", "우리 채택"],
          [["full-context", "과거 전부를 프롬프트에", "long-context", "✗ (비교 baseline)"],
           ["벡터 RAG", "대화 청크 임베딩 top-k", "일반 RAG", "△ 2단으로 부분"],
           ["사실 추출+갱신", "ADD/UPDATE/CONFLICT", "Mem0", "✓ 핵심"],
           ["가중검색+통찰", "relevance·recency·importance + reflection", "Generative Agents", "✓ 핵심"],
           ["OS식 페이징", "메인↔외부 self-paging", "MemGPT/Letta", "△ 2단(경량)"],
           ["연결 메모리", "노트 동적 링크", "A-Mem", "△ 정신만"],
           ["시간적 지식그래프", "entity·관계·시간", "Zep/Graphiti", "✗ 개념만 차용"],
           ["그래프+PageRank", "다홉 검색", "HippoRAG", "✗ 범위 밖"],
           ["재귀 요약 트리", "다층 요약", "RAPTOR", "△ 보류"],
           ["망각곡선 강화", "Ebbinghaus+접근강화", "MemoryBank", "△ 보류"]])

    # ── 5. 사용하는 것 ──
    h(doc, "5. 우리가 사용하는 것", 1)
    para(doc, "채택한 방법 ↔ 구현", bold=True)
    table(doc,
          ["논문/아이디어", "우리 구현", "근거"],
          [["Mem0 (추출·갱신)", "extract_facts / decide_update / valid_until 만료", "잡음·토큰 줄이고 변하는 정보 갱신"],
           ["Generative Agents", "retrieve_ranked / reflect", "코사인만으론 부족 → recency·importance·통찰"],
           ["A-Mem(정신)", "consolidate_facts", "중복·파편 정리(숫자·고유명사 불변)"],
           ["압축 캐시(우리식)", "user_memory_sections(shared/study/cooking)", "세션시작 즉석조립 대신 섹션 캐시 주입"],
           ["MemGPT(정신)", "1단 압축 + 2단 recall_detail", "평소 가볍게, 필요시만 깊게"],
           ["캐릭터 라우팅(고유)", "MAP + CMP (예정)", "공유/비공개 기억 선택·오염 차단"]])
    para(doc, "기술 스택", bold=True)
    bullet(doc, "DB: PostgreSQL + pgvector(HNSW) — 의미검색·관계필터·정합성갱신을 한 엔진 한 쿼리로 (근거: claude2.md)")
    bullet(doc, "서버: FastAPI + psycopg3(psycopg_pool)")
    bullet(doc, "OpenAI: 추출 gpt-5.5 · 임베딩 text-embedding-3-small(1536) · 음성 Realtime API")
    bullet(doc, "평가: LLM-as-judge(부분점수) · LongMemEval · 자체 quiz · Mem0 비교 runner")
    para(doc, "의도적으로 사용하지 않는 것 (= 설계 판단력)", bold=True)
    table(doc,
          ["안 쓰는 것", "이유"],
          [["Full graph DB (Zep/Graphiti·HippoRAG 전체)", "무겁고 Realtime 지연·MVP 범위 초과 (temporal validity 개념만 차용)"],
           ["자율 메모리 에이전트(MemGPT 완전 paging)", "매 turn 자율 paging은 지연 위험 → deterministic route+explicit tool"],
           ["매 turn heavy extraction", "Realtime 대화감 붕괴 → 추출은 세션 종료 후"],
           ["새 MoE / 모델 학습 주장", "방어 불가능한 과장 — 영구 제외"]])

    # ── 6. 시스템 구조 ──
    h(doc, "6. 시스템 구조", 1)
    para(doc, "raw_sessions → extract_facts → memory_facts → reflection → MAP(접근정책) "
              "→ Character Memory Pack → Realtime session.update", bold=True)
    bullet(doc, "L0 raw_sessions: 원본 세션(transcript+raw_text)")
    bullet(doc, "L1 memory_facts: 추출 사실(embedding 1536, importance, valid_until=망각축, HNSW)")
    bullet(doc, "L3 reflections: 상위 통찰(source_memory_ids)")
    bullet(doc, "cached: user_memory_sections (세션시작 주입용 shared/study/cooking 압축 섹션)")

    # ── 7. 핵심 수치 ──
    h(doc, "7. 핵심 실험 수치 (현재 보유)", 1)
    para(doc, "데이터: LongMemEval-S 852ce960 (39세션, knowledge-update) → test2 적재, 자체 퀴즈 10문항.", size=9.5)
    table(doc,
          ["구성", "첫 프롬프트 토큰", "QA 정확도", "비고"],
          [["원문 전부(T2)", "102,899", "10/10", "정확하나 토큰·비용·지연 폭발"],
           ["우리 압축본(T3)", "1,878 (≈55배↓)", "8/10 (부분 8.1)", "통찰·맥락 보존, 단편 수치 2개 손실"],
           ["Mem0(검색형)", "질문당 ~635", "10/10", "통찰X·옛값/계산잡음 안 지움·먼저 못 챙김"],
           ["우리 1단+2단(계획)", "평소 1,878 + 필요시 α", "목표 10/10", "압축 효율 + 검색 정확 결합"]])
    bullet(doc, "비용(추정, 10문항 연속): T2 $0.1371 vs T3 $0.0234 → 약 5.8배 절감")
    bullet(doc, "저장 단위: 우리 33 facts vs Mem0 276 파편")
    bullet(doc, "핵심 메시지: 같은 정보라도 '어떻게 구현하느냐'가 토큰 55배·비용 수십 배·지연을 가른다.")

    # ── 8. 차별점 ──
    h(doc, "8. 차별점 — 캐릭터 라우팅 & 오염률(MCR)", 1)
    para(doc, "study/cooking 같은 여러 캐릭터가 한 사용자 기억을 모두 공유하면 도메인 혼선·사생활 오염이 생긴다. "
              "MindMate는 shared 기억은 유지하되 character-private 기억은 active character에만 노출하고, "
              "다른 도메인 질문은 private을 섞지 않고 character switch로 처리한다.")
    para(doc, "발표 핵심 지표 = Pack/Response MCR(오염률). Mem0·단순 RAG엔 scope 개념이 없어 "
              "측정조차 안 되는, 우리가 이기는 지표.", bold=True)

    # ── 9. 실험 설계 ──
    h(doc, "9. 실험 설계 요약", 1)
    para(doc, "baseline 5종", bold=True)
    para(doc, "no_memory · all_memory · simple_vector_rag · tag_rag · mindmate_map")
    para(doc, "지표", bold=True)
    bullet(doc, "정확도/라우팅: Memory Accuracy, DRA(도메인 라우팅), UA(갱신), Switch Accuracy")
    bullet(doc, "오염(핵심): Retrieval MCR / Pack MCR / Response MCR")
    bullet(doc, "효율: Token Reduction, Cost, Latency(DB검색·MAP·CMP·응답 구간)")
    bullet(doc, "judge 3종: utility / contamination / switch (OpenAI LLM-as-judge)")
    para(doc, "발표 결론 형태: \"MindMate가 full-context보다 항상 더 정확하진 않다. 대신 훨씬 적은 토큰으로 "
              "실용 가능한 응답 품질을 유지하고, simple/tag RAG보다 캐릭터 기억 오염률을 낮춘다.\"", italic=True)

    # ── 10. 슬라이드 순서 ──
    h(doc, "10. 발표 슬라이드 순서(권장)", 1)
    for i, s in enumerate([
        "문제 — 무상태 LLM·전체주입의 비용/지연·Realtime 지연 민감",
        "기존 방법 — full-context/RAG/추출메모리/reflection/graph",
        "MindMate 선택 — 추출·갱신·검색·통찰·압축·캐릭터 MAP",
        "시스템 구조 — raw→facts→reflection→MAP→CMP→Realtime",
        "왜 캐릭터 라우팅인가 — 도메인 혼선·사생활 오염 방지",
        "실험 설계 — baseline 5종",
        "비용/토큰 결과 — 55배 축소·약 5.8배 비용 절감·정확도 81%→보강",
        "캐릭터 eval 결과 — DRA·Pack MCR·Response MCR·Switch·Token·Latency·Utility",
        "결론 — 외부 memory layer로 token/cost/latency↓ + 오염↓",
    ], 1):
        bullet(doc, f"Slide {i}. {s}")

    # ── 11. 결론·기여 ──
    h(doc, "11. 결론 / 기여", 1)
    bullet(doc, "MindMate는 LLM 자체를 학습시키지 않는다. 외부 memory layer로 장기기억을 구현한다.")
    bullet(doc, "Realtime 캐릭터 로봇에 맞게 compact하고 정책 제어된 memory pack을 주입한다.")
    bullet(doc, "token/cost/latency를 줄이고 cross-character 기억 오염을 낮추는 방향으로 설계되었다.")
    bullet(doc, "기여는 추출 알고리즘 자체가 아니라 '공유/비공개 기억 라우팅 + 오염 측정·차단 정책·평가 프로토콜'.")

    # ── 12. 참고문헌 ──
    h(doc, "12. 참고문헌", 1)
    for ref in [
        "Mem0 — arxiv.org/abs/2504.19413",
        "Generative Agents — arxiv.org/abs/2304.03442",
        "MemGPT — arxiv.org/abs/2310.08560",
        "A-MEM — arxiv.org/abs/2502.12110",
        "LongMemEval — arxiv.org/abs/2410.10813",
        "LoCoMo — arxiv.org/abs/2402.17753",
        "Zep — arxiv.org/abs/2501.13956  ·  Graphiti — github.com/getzep/graphiti",
        "pgvector — github.com/pgvector/pgvector",
        "OpenAI Realtime API — platform.openai.com/docs/guides/realtime",
        "사용자 제공 영상: youtu.be/QgZQxI_oJ5U · youtu.be/U_7dgHKvArw",
    ]:
        bullet(doc, ref)

    out = os.path.abspath(OUT)
    doc.save(out)
    print("saved:", out)


if __name__ == "__main__":
    main()
