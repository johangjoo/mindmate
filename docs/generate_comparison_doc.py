"""Mindmate vs 기존 AI 서비스 비교 문서 생성"""

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import os

# 한글 폰트 등록 (Windows 기본 폰트)
FONT_PATHS = [
    "C:/Windows/Fonts/malgun.ttf",
    "C:/Windows/Fonts/NanumGothic.ttf",
    "C:/Windows/Fonts/gulim.ttc",
]
FONT_NAME = "Korean"
for path in FONT_PATHS:
    if os.path.exists(path):
        pdfmetrics.registerFont(TTFont(FONT_NAME, path))
        break

W, H = A4

def build_styles():
    base = getSampleStyleSheet()
    def s(name, parent="Normal", **kw):
        return ParagraphStyle(name, parent=base[parent], fontName=FONT_NAME, **kw)

    return {
        "title":    s("T", "Title",   fontSize=22, spaceAfter=6, textColor=colors.HexColor("#1a1a2e")),
        "subtitle": s("ST",           fontSize=13, spaceAfter=16, textColor=colors.HexColor("#4a4a8a"), leading=18),
        "h1":       s("H1", "Heading1", fontSize=15, spaceBefore=14, spaceAfter=6,
                       textColor=colors.HexColor("#1a1a2e"), borderPad=2),
        "h2":       s("H2", "Heading2", fontSize=12, spaceBefore=10, spaceAfter=4,
                       textColor=colors.HexColor("#3a3a6a")),
        "body":     s("B",            fontSize=10, leading=16, spaceAfter=6),
        "small":    s("S",            fontSize=9,  leading=14, textColor=colors.HexColor("#555555")),
        "quote":    s("Q",            fontSize=10, leading=16, leftIndent=12,
                       textColor=colors.HexColor("#333366"),
                       borderColor=colors.HexColor("#aaaadd"),
                       borderLeftWidth=3, borderPad=6, backColor=colors.HexColor("#f0f0ff")),
        "bullet":   s("BU",           fontSize=10, leading=16, leftIndent=14, spaceAfter=3,
                       bulletIndent=4),
    }

def cell(text, style, bold=False):
    txt = f"<b>{text}</b>" if bold else text
    return Paragraph(txt, style)

def make_pdf(output_path: str):
    doc = SimpleDocTemplate(
        output_path, pagesize=A4,
        leftMargin=20*mm, rightMargin=20*mm,
        topMargin=22*mm, bottomMargin=22*mm,
    )
    st = build_styles()
    story = []

    # ── 제목 ──────────────────────────────────────────────────
    story.append(Paragraph("Mindmate 차별성 분석 보고서", st["title"]))
    story.append(Paragraph("기존 AI 서비스 메모리·능동성 한계 vs Mindmate 핵심 차별점", st["subtitle"]))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#4a4a8a")))
    story.append(Spacer(1, 8))

    # ── 1. 프로젝트 핵심 개념 ──────────────────────────────────
    story.append(Paragraph("1. Mindmate 프로젝트 핵심 개념", st["h1"]))
    story.append(Paragraph(
        "Mindmate는 사용자의 모든 대화 내용을 누적 저장하고, 이를 분석해 사용자에게 "
        "능동적으로 행동을 추천하는 AI 동반자 로봇입니다. "
        "기존 AI 스피커·챗봇과의 결정적 차이는 <b>장기 기억 기반 개인화</b>와 "
        "<b>AI의 능동적 선제 개입</b>에 있습니다.",
        st["body"]
    ))

    # ── 2. 기존 AI 서비스 메모리 한계 (수치) ──────────────────
    story.append(Paragraph("2. 기존 AI 서비스 메모리 한계 — 공식 수치 근거", st["h1"]))

    story.append(Paragraph("2-1. ChatGPT Memory (OpenAI)", st["h2"]))
    items_gpt = [
        "메모리 기능 도입: 2024년 2월 공식 출시",
        "저장 용량 한도: 약 6,000 tokens (커뮤니티 실측치, 약 45,000자 분량)",
        "2025년 2월 OpenAI 공식 발표로 25% 증가 (이전 대비 ~1,500 tokens 추가)",
        "저장 방식: 대화 원문 전체가 아닌, AI가 선별한 단문 항목만 저장",
        '  예) "User works at Meridian Health" / "User prefers bullet points"',
        "메모리가 가득 차면: AI가 자동으로 오래된 항목 정리 (2025년 10월 도입)",
        "Temporary Chat 사용 시: 메모리 저장 없음, 72시간 후 자동 삭제",
        "Free 플랜: Saved Memories만 지원, 과거 대화 참조(Reference Chat History) 불가",
    ]
    for item in items_gpt:
        prefix = "• " if not item.startswith("  ") else "   - "
        story.append(Paragraph(prefix + item.strip(), st["bullet"]))
    story.append(Paragraph(
        "출처: OpenAI Help Center — Memory FAQ (help.openai.com/en/articles/8590148) | "
        "OpenAI 공식 X (@OpenAI, 2025.02)",
        st["small"]
    ))
    story.append(Spacer(1, 6))

    story.append(Paragraph("2-2. Google Gemini Memory (Personalization)", st["h2"]))
    items_gem = [
        "메모리 기능 도입: 2025년 (실험적 기능, 전체 적용 진행 중)",
        "저장 용량 한도: 공식 수치 미공개",
        "저장 방식: AI가 자동 생성한 요약 프로필로 저장 (원문 대화 보존 X)",
        "저장 형태: 인구통계·관심사·관계·이벤트 등 카테고리별 요약 항목",
        "Temporary Chat 사용 시: 메모리 저장 없음, 72시간 후 자동 삭제",
        "미지원 계정: 학교·직장 Google Workspace 계정, 만 18세 미만, EEA·영국",
    ]
    for item in items_gem:
        story.append(Paragraph("• " + item, st["bullet"]))
    story.append(Paragraph(
        "출처: Google AI Developers Docs (ai.google.dev/gemini-api/docs/long-context) | "
        "Google Support (support.google.com/gemini/answer/16598469)",
        st["small"]
    ))
    story.append(Spacer(1, 6))

    story.append(Paragraph("2-3. AI 스피커 계열 (카카오미니 / Alexa / Google Assistant)", st["h2"]))
    items_spk = [
        "카카오미니: 세션 내 맥락만 유지, 세션 종료 후 장기 기억 없음",
        "네이버 CLOVA X: 장기 기억 기능 없이 2026년 4월 9일 서비스 종료",
        "  (ChatGPT 이용률 41.8% vs 클로바X 2.0% — 서비스 경쟁력 상실)",
        "Amazon Alexa (구형): 장기 기억 기능 없음, 세션 종료 후 소멸",
        "Amazon Alexa+ (2025 신형): 장기 기억 도입, 단 별도 구독 필요",
        "Google Assistant: Gemini로 대체 중, 기존 Assistant는 장기 기억 없음",
    ]
    for item in items_spk:
        prefix = "• " if not item.startswith("  ") else "   - "
        story.append(Paragraph(prefix + item.strip(), st["bullet"]))
    story.append(Paragraph(
        "출처: 카카오ai 공식 페이지 | 이데일리 (2026.04.09) | Tom's Guide — Alexa+ 분석",
        st["small"]
    ))
    story.append(Spacer(1, 10))

    # ── 3. 서비스 비교표 ──────────────────────────────────────
    story.append(Paragraph("3. 서비스별 핵심 기능 비교표", st["h1"]))

    header_style = ParagraphStyle("TH", fontName=FONT_NAME, fontSize=9,
                                  textColor=colors.white, alignment=1, leading=13)
    cell_style   = ParagraphStyle("TD", fontName=FONT_NAME, fontSize=9,
                                  alignment=1, leading=13)
    cell_l       = ParagraphStyle("TDL", fontName=FONT_NAME, fontSize=9,
                                  alignment=0, leading=13)

    def h(t): return Paragraph(f"<b>{t}</b>", header_style)
    def c(t): return Paragraph(t, cell_style)
    def cl(t): return Paragraph(t, cell_l)

    table_data = [
        [h("항목"), h("AI 스피커\n(카카오·Alexa)"), h("ChatGPT\n(Plus)"), h("Google\nGemini"), h("Mindmate")],
        [cl("장기 기억"), c("없음"), c("있음\n(~6,000 tokens)"), c("있음\n(용량 미공개)"), c("있음\n(DB 용량까지)")],
        [cl("원문 대화 보존"), c("X"), c("X\n(요약 항목만)"), c("X\n(프로필 요약)"), c("O\n(전량 누적)")],
        [cl("저장 주체"), c("-"), c("AI 자동 선별"), c("AI 자동 선별"), c("자동 전량 저장")],
        [cl("능동적 선제 개입"), c("X"), c("X"), c("X"), c("O\n(감정 기반 제안)")],
        [cl("감정 분석"), c("X"), c("X"), c("X"), c("O\n(일·주·월 단위)")],
        [cl("물리적 공간 존재"), c("O\n(범용 명령)"), c("X"), c("X"), c("O\n(센서 연동)")],
        [cl("메모리 만료·삭제"), c("-"), c("자동 정리\n(구형: 수동 삭제)"), c("72시간\n(임시채팅)"), c("없음")],
    ]

    col_widths = [38*mm, 30*mm, 30*mm, 30*mm, 32*mm]
    tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND",   (0, 0), (-1, 0),  colors.HexColor("#1a1a2e")),
        ("BACKGROUND",   (0, 1), (0, -1),  colors.HexColor("#f0f0ff")),
        ("BACKGROUND",   (4, 1), (4, -1),  colors.HexColor("#e8f5e9")),
        ("ROWBACKGROUNDS",(1, 1),(-1, -1), [colors.white, colors.HexColor("#f9f9f9")]),
        ("GRID",         (0, 0), (-1, -1), 0.5, colors.HexColor("#cccccc")),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING",   (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 5),
        ("LEFTPADDING",  (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("BOX",          (0, 0), (-1, -1), 1, colors.HexColor("#4a4a8a")),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 12))

    # ── 4. 핵심 차별점 요약 ────────────────────────────────────
    story.append(Paragraph("4. 발표용 핵심 차별점 3가지", st["h1"]))

    diffs = [
        ("① 장기 기억 기반 개인화",
         "ChatGPT·Gemini도 기억 기능을 추가했지만, AI가 선별한 요약 항목만 저장됩니다. "
         "Mindmate는 대화 원문 전체를 날짜별로 누적 보존하여 맥락 손실이 없습니다."),
        ("② 능동적 선제 개입",
         "기존 AI는 항상 사용자가 먼저 말해야 합니다. "
         "Mindmate는 누적된 감정 분석 결과를 기반으로 AI가 먼저 행동을 제안합니다. "
         "예) '요즘 피로 패턴이 감지됐어요. 오늘은 일찍 쉬는 건 어떨까요?'"),
        ("③ 생활 공간 속 물리적 존재",
         "스마트폰 앱 실행 없이, 방 안의 로봇에게 이름을 부르면 바로 연결됩니다. "
         "온도·습도·조도 센서와 연동해 현재 환경 맥락도 대화에 반영됩니다."),
    ]
    for title, desc in diffs:
        story.append(Paragraph(f"<b>{title}</b>", st["body"]))
        story.append(Paragraph(desc, st["body"]))
        story.append(Spacer(1, 4))

    # ── 5. 발표용 한 줄 요약 ──────────────────────────────────
    story.append(Paragraph("5. 발표용 핵심 한 줄 요약", st["h1"]))
    story.append(Paragraph(
        '"ChatGPT도 기억 기능이 생겼지만, 원문이 아닌 AI가 선별한 메모 ~6,000 tokens 분량만 남습니다. '
        'Mindmate는 한 말을 전부 저장하고, 그 위에서 감정을 분석하며, AI가 먼저 말을 겁니다."',
        st["quote"]
    ))
    story.append(Spacer(1, 10))

    # ── 6. 출처 목록 ──────────────────────────────────────────
    story.append(HRFlowable(width="100%", thickness=0.8, color=colors.HexColor("#aaaaaa")))
    story.append(Spacer(1, 6))
    story.append(Paragraph("참고 출처", st["h2"]))
    sources = [
        "OpenAI — Memory and new controls for ChatGPT: openai.com/index/memory-and-new-controls-for-chatgpt",
        "OpenAI Help Center — Memory FAQ: help.openai.com/en/articles/8590148-memory-faq",
        "OpenAI 공식 X (@OpenAI) — 메모리 25% 증가 발표 (2025.02)",
        "OpenAI Community — ChatGPT memory limit discussion: community.openai.com",
        "Google AI Developers — Long context: ai.google.dev/gemini-api/docs/long-context",
        "Google Support — Gemini Apps limits: support.google.com/gemini/answer/16598469",
        "이데일리 — 네이버 클로바X 서비스 종료 (2026.04.09)",
        "Tom's Guide — Alexa+: tomsguide.com/ai/alexa-release-date",
        "Embrace The Red — ChatGPT memory 기술 분석: embracethered.com",
    ]
    for src in sources:
        story.append(Paragraph("• " + src, st["small"]))

    doc.build(story)
    print(f"PDF 생성 완료: {output_path}")


if __name__ == "__main__":
    output = os.path.join(os.path.dirname(__file__), "Mindmate_차별성분석.pdf")
    make_pdf(output)
