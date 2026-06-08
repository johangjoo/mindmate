from __future__ import annotations

from datetime import date
from pathlib import Path
from textwrap import wrap

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont


OUT_DIR = Path(__file__).resolve().parent
DOCX_PATH = OUT_DIR / "MindMate_memory_method_draft.docx"
DIAGRAM_PATH = OUT_DIR / "MindMate_memory_pipeline.png"

FONT_BODY = "Malgun Gothic"
FONT_LATIN = "Calibri"
BLUE = RGBColor(46, 116, 181)
DARK_BLUE = RGBColor(31, 77, 120)
INK = RGBColor(20, 31, 43)
MUTED = RGBColor(90, 98, 110)
LIGHT_GRAY = "F2F4F7"
LIGHT_BLUE = "E8EEF5"
CALLOUT = "F4F6F9"


def set_run_font(run, size: float | None = None, bold: bool | None = None, color: RGBColor | None = None) -> None:
    run.font.name = FONT_BODY
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
    run._element.rPr.rFonts.set(qn("w:ascii"), FONT_LATIN)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_LATIN)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def set_style_font(style, size: float, color: RGBColor | None = None, bold: bool | None = None) -> None:
    style.font.name = FONT_BODY
    style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
    style._element.rPr.rFonts.set(qn("w:ascii"), FONT_LATIN)
    style._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_LATIN)
    style.font.size = Pt(size)
    if color is not None:
        style.font.color.rgb = color
    if bold is not None:
        style.font.bold = bold


def shade_cell(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, v in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(v))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color="D0D7DE", size="4") -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = f"w:{edge}"
        element = borders.find(qn(tag))
        if element is None:
            element = OxmlElement(tag)
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color)


def set_table_width(table, widths_cm: list[float]) -> None:
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for row in table.rows:
        for idx, width in enumerate(widths_cm):
            if idx < len(row.cells):
                row.cells[idx].width = Cm(width)
                set_cell_margins(row.cells[idx])
                row.cells[idx].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def style_table(table, header_fill: str = LIGHT_GRAY) -> None:
    set_table_borders(table)
    for cell in table.rows[0].cells:
        shade_cell(cell, header_fill)
        for p in cell.paragraphs:
            for r in p.runs:
                set_run_font(r, 9.5, True, INK)
    for row in table.rows[1:]:
        for cell in row.cells:
            for p in cell.paragraphs:
                for r in p.runs:
                    set_run_font(r, 9.3, None, INK)


def add_para(doc: Document, text: str = "", style: str | None = None, after: int | None = None):
    p = doc.add_paragraph(text, style=style)
    if after is not None:
        p.paragraph_format.space_after = Pt(after)
    for run in p.runs:
        set_run_font(run)
    return p


def add_heading(doc: Document, text: str, level: int = 1):
    p = doc.add_heading(text, level=level)
    for run in p.runs:
        if level == 1:
            set_run_font(run, 16, True, BLUE)
        elif level == 2:
            set_run_font(run, 13, True, BLUE)
        else:
            set_run_font(run, 12, True, DARK_BLUE)
    return p


def add_bullet(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    set_run_font(run, 10.5)


def add_number(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    set_run_font(run, 10.5)


def add_callout(doc: Document, title: str, body: str, fill: str = CALLOUT) -> None:
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(table, color="C9D4E2")
    cell = table.cell(0, 0)
    shade_cell(cell, fill)
    set_cell_margins(cell, top=120, bottom=120, start=160, end=160)
    p = cell.paragraphs[0]
    run = p.add_run(title)
    set_run_font(run, 10.5, True, DARK_BLUE)
    p2 = cell.add_paragraph()
    run2 = p2.add_run(body)
    set_run_font(run2, 10.2, None, INK)
    doc.add_paragraph()


def create_pipeline_diagram(path: Path) -> None:
    width, height = 1650, 1050
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    font_path = Path(r"C:\Windows\Fonts\malgun.ttf")
    bold_path = Path(r"C:\Windows\Fonts\malgunbd.ttf")
    font = ImageFont.truetype(str(font_path), 31)
    small = ImageFont.truetype(str(font_path), 24)
    bold = ImageFont.truetype(str(bold_path if bold_path.exists() else font_path), 38)

    title = "MindMate 장기기억 파이프라인"
    draw.text((60, 40), title, font=bold, fill=(20, 31, 43))

    boxes = [
        ("1. 세션 원문 저장", "raw_sessions에 transcript와 raw_text를 보존\nuser_id, session_date, character_id 함께 저장", 70, 140),
        ("2. 기억 후보 추출", "LLM이 장기적으로 의미 있는 정보만 fact 후보로 추출\nschema와 scope 부여", 560, 140),
        ("3. 기억 갱신", "embedding으로 유사 후보 검색\nADD / UPDATE / NOOP / CONFLICT 판정\n삭제 대신 archived로 보존", 1050, 140),
        ("4. 섹션 캐시", "user_memory_sections 갱신\nshared / study / cooking 기억을 점수 기반 선별", 315, 560),
        ("5. Realtime 반영", "캐릭터 prompt + 사용자 프로필\n+ shared 기억 + active character 기억\n세부 기억은 recall_memory로 검색", 805, 560),
    ]

    box_w, box_h = 390, 285
    for idx, (head, body, x, y) in enumerate(boxes):
        draw.rounded_rectangle((x, y, x + box_w, y + box_h), radius=18, fill=(244, 246, 249), outline=(174, 190, 210), width=3)
        draw.text((x + 22, y + 24), head, font=font, fill=(31, 77, 120))
        yy = y + 85
        for raw_line in body.split("\n"):
            for line in wrap(raw_line, 25):
                draw.text((x + 22, yy), line, font=small, fill=(35, 45, 58))
                yy += 36

    def arrow(x1, y1, x2, y2):
        draw.line((x1, y1, x2, y2), fill=(46, 116, 181), width=5)
        if abs(x2 - x1) > abs(y2 - y1):
            direction = 1 if x2 > x1 else -1
            draw.polygon([(x2, y2), (x2 - 18 * direction, y2 - 12), (x2 - 18 * direction, y2 + 12)], fill=(46, 116, 181))
        else:
            direction = 1 if y2 > y1 else -1
            draw.polygon([(x2, y2), (x2 - 12, y2 - 18 * direction), (x2 + 12, y2 - 18 * direction)], fill=(46, 116, 181))

    arrow(70 + box_w + 15, 282, 560 - 20, 282)
    arrow(560 + box_w + 15, 282, 1050 - 20, 282)
    draw.line((1245, 140 + box_h + 12, 1245, 500), fill=(46, 116, 181), width=5)
    draw.line((1245, 500, 510, 500), fill=(46, 116, 181), width=5)
    arrow(510, 500, 510, 560 - 20)
    arrow(315 + box_w + 15, 705, 805 - 20, 705)

    note_y = 900
    notes = [
        ("프롬프트 제외", "outdated, sensitive, blocked, 만료, 다른 캐릭터 private"),
        ("선별 점수", "importance, recency, confidence, character fit"),
        ("검색 보완", "프롬프트 밖의 세부 기억은 recall_memory로 조회"),
    ]
    for i, (head, body) in enumerate(notes):
        x = 80 + i * 520
        draw.rounded_rectangle((x, note_y, x + 470, note_y + 90), radius=15, fill=(232, 238, 245), outline=(174, 190, 210), width=2)
        draw.text((x + 18, note_y + 16), head, font=small, fill=(31, 77, 120))
        draw.text((x + 18, note_y + 52), body, font=ImageFont.truetype(str(font_path), 20), fill=(35, 45, 58))

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


def add_source_note(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(text)
    set_run_font(r, 8.5, None, MUTED)


def build_doc() -> None:
    create_pipeline_diagram(DIAGRAM_PATH)
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin = Inches(1)
    sec.bottom_margin = Inches(1)
    sec.left_margin = Inches(1)
    sec.right_margin = Inches(1)
    sec.header_distance = Inches(0.492)
    sec.footer_distance = Inches(0.492)

    styles = doc.styles
    set_style_font(styles["Normal"], 11, INK)
    styles["Normal"].paragraph_format.space_after = Pt(6)
    styles["Normal"].paragraph_format.line_spacing = 1.10
    set_style_font(styles["Heading 1"], 16, BLUE, True)
    styles["Heading 1"].paragraph_format.space_before = Pt(16)
    styles["Heading 1"].paragraph_format.space_after = Pt(8)
    set_style_font(styles["Heading 2"], 13, BLUE, True)
    styles["Heading 2"].paragraph_format.space_before = Pt(12)
    styles["Heading 2"].paragraph_format.space_after = Pt(6)
    set_style_font(styles["Heading 3"], 12, DARK_BLUE, True)
    styles["Heading 3"].paragraph_format.space_before = Pt(8)
    styles["Heading 3"].paragraph_format.space_after = Pt(4)
    set_style_font(styles["List Bullet"], 10.5, INK)
    set_style_font(styles["List Number"], 10.5, INK)

    header = sec.header.paragraphs[0]
    header.text = "MindMate Memory Method Draft"
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for run in header.runs:
        set_run_font(run, 8.5, None, MUTED)

    footer = sec.footer.paragraphs[0]
    footer.text = "Draft for presentation and design justification"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        set_run_font(run, 8.5, None, MUTED)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("MindMate 장기기억 시스템 설계 방법론 초안")
    set_run_font(run, 21, True, RGBColor(11, 37, 69))
    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run("Realtime API 기반 음성 로봇을 위한 캐릭터 범위 장기기억 계층")
    set_run_font(run, 12.5, None, MUTED)
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = meta.add_run(f"초안 v0.1 | 작성일 {date.today().isoformat()} | MindMate 프로젝트")
    set_run_font(run, 10.5, None, MUTED)

    doc.add_paragraph()
    add_callout(
        doc,
        "문서 목적",
        "이 문서는 투고용 논문이 아니라, MindMate의 기억 시스템을 왜 이렇게 설계했는지 논리적으로 설명하기 위한 기술보고서 초안이다. "
        "논문에서 차용한 개념과 프로젝트에서 직접 설계한 부분을 분리해, 발표·심사·피드백 상황에서 방어 가능한 설명 구조를 제공한다.",
        fill=LIGHT_BLUE,
    )

    add_heading(doc, "초록", 1)
    add_para(
        doc,
        "MindMate는 OpenAI Realtime API를 이용한 음성 대화형 로봇에 장기기억 계층을 결합하는 프로젝트이다. "
        "일반적인 대화 API는 이전 대화 상태를 이어가는 기능을 제공할 수 있지만, 사용자의 선호, 일정, 학습 상태, 캐릭터별 문맥을 구조화된 장기기억으로 추출하고 갱신하며 현재 세션에 맞게 선별하는 기능은 애플리케이션 계층에서 별도로 설계해야 한다. "
        "본 문서는 MindMate가 raw session을 보존한 뒤 LLM 기반 fact extraction, Mem0식 memory update, Generative Agents식 중요도·최신성·관련성 선별, A-MEM식 구조화된 note와 memory evolution 개념을 조합해 Realtime 음성 세션에 적용한 방식을 정리한다. "
        "핵심 아이디어는 모든 대화 원문을 매번 프롬프트에 누적하는 대신, 장기적으로 의미 있는 기억만 fact로 추출하고 shared, study, cooking 범위로 분리한 뒤 현재 캐릭터에 필요한 기억만 memory-pack으로 조립하는 것이다.",
    )
    add_para(doc, "키워드: 장기기억, Realtime API, LLM agent memory, Mem0, Generative Agents, A-MEM, character-scoped memory")

    add_heading(doc, "1. 문제 정의", 1)
    add_heading(doc, "1.1 대화 상태와 장기기억의 차이", 2)
    add_para(
        doc,
        "OpenAI의 Conversation State나 Gemini의 multi-turn chat처럼 API 수준에서 대화 상태를 이어가는 기능은 존재한다. "
        "그러나 이는 주로 이전 메시지, 도구 호출, 도구 출력과 같은 conversation item을 보존하거나 다시 전달하는 방식에 가깝다. "
        "이 방식만으로는 사용자의 장기 선호, 반복 일정, 학습 진도, 캐릭터별로 사용 가능한 기억을 자동으로 분리·갱신·선별하기 어렵다. "
        "또한 대화가 길어질수록 context window, 입력 토큰 비용, 응답 지연, 불필요한 정보 혼입 문제가 발생한다.",
    )
    add_heading(doc, "1.2 MindMate가 해결하려는 문제", 2)
    for item in [
        "음성 로봇이 사용자와 여러 날에 걸쳐 대화하더라도 이전 선호와 진행 상태를 기억해야 한다.",
        "Realtime 세션 시작 시 모든 과거 대화 원문을 넣지 않고도 필요한 기억을 반영해야 한다.",
        "study와 cooking처럼 목적이 다른 캐릭터가 서로 다른 기억을 우선 사용해야 한다.",
        "새로운 대화가 기존 기억과 중복되거나 충돌할 때 무조건 누적하지 않고 갱신 정책을 적용해야 한다.",
        "프롬프트에 들어가지 않은 세부 기억도 필요 시 검색할 수 있어야 한다.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "2. 관련 연구와 차용 범위", 1)
    add_para(
        doc,
        "MindMate는 특정 논문 하나를 그대로 복제한 시스템이 아니라, 장기기억 연구에서 반복적으로 등장하는 핵심 개념을 Realtime 음성 로봇 환경에 맞게 재구성한 시스템이다. "
        "따라서 아래 표는 논문에서 차용한 부분과 프로젝트에서 직접 설계한 부분을 분리해 설명한다.",
    )
    table = doc.add_table(rows=1, cols=4)
    hdr = table.rows[0].cells
    hdr[0].text = "근거"
    hdr[1].text = "핵심 개념"
    hdr[2].text = "MindMate 적용"
    hdr[3].text = "직접 변형한 부분"
    rows = [
        (
            "Generative Agents [1]",
            "Memory stream, reflection, recency·importance·relevance 기반 retrieval",
            "raw_sessions 보존, memory_facts 선별 점수화, 장기기억 기반 응답",
            "게임/시뮬레이션 agent가 아니라 Realtime 음성 로봇의 prompt section으로 변환",
        ),
        (
            "Mem0 [2]",
            "대화에서 salient memory 추출, 기존 memory와 비교 후 update operation 수행",
            "LLM fact extraction, embedding 유사 후보 검색, ADD/UPDATE/NOOP/CONFLICT 판단",
            "DELETE 대신 archived 보존으로 시간 추적과 검증 가능성을 유지",
        ),
        (
            "A-MEM [3]",
            "Atomic note, keyword/tag/context description, link generation, memory evolution",
            "content, summary_for_prompt, memory_type, domain_tags, scope, event_time 등 구조화",
            "그래프 DB 대신 PostgreSQL/pgvector와 캐릭터 section cache로 단순화",
        ),
        (
            "LoCoMo [4]",
            "장기 대화 기억을 single-hop, multi-hop, temporal 등으로 평가",
            "기억 정확도, 시간 질문, 캐릭터 전환 후 회상 질문 평가 기준으로 활용",
            "졸업작품 규모에 맞게 축소된 custom quiz와 시나리오 평가로 적용",
        ),
    ]
    for row in rows:
        cells = table.add_row().cells
        for idx, text in enumerate(row):
            cells[idx].text = text
    set_table_width(table, [3.2, 4.2, 4.8, 4.2])
    style_table(table)
    add_source_note(doc, "표 1. 관련 연구와 MindMate 적용 범위. 각 논문의 전체 알고리즘을 완전 복제한 것이 아니라, Realtime 음성 로봇에 필요한 개념을 선별 적용하였다.")

    add_heading(doc, "3. 제안 방법", 1)
    add_para(
        doc,
        "제안 방법은 세션 종료 후 실행되는 write pipeline과 Realtime 세션 시작 시 실행되는 read pipeline으로 나뉜다. "
        "write pipeline은 대화 원문을 구조화된 기억으로 바꾸고, read pipeline은 현재 캐릭터에 필요한 기억만 실행 프롬프트에 조립한다.",
    )
    doc.add_picture(str(DIAGRAM_PATH), width=Inches(6.45))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = cap.add_run("그림 1. raw session에서 캐릭터별 Realtime 실행 프롬프트까지의 전체 흐름")
    set_run_font(r, 9, None, MUTED)

    add_heading(doc, "3.1 원문 보존: raw_sessions", 2)
    add_para(
        doc,
        "Realtime 세션이 종료되면 user와 assistant의 turn을 그대로 `raw_sessions.transcript`에 저장하고, 동시에 `role: text` 형식으로 결합한 `raw_text`를 저장한다. "
        "이 계층은 기억 추출의 근거 원문이므로 삭제하거나 요약으로 대체하지 않는다. "
        "세션에는 `user_id`, `character_id`, `session_date`를 함께 저장해 이후 기억의 소유자, 캐릭터 범위, 시간 판단 기준으로 사용한다.",
    )

    add_heading(doc, "3.2 기억 후보 추출: LLM 기반 fact extraction", 2)
    add_para(
        doc,
        "대화 원문 전체를 장기기억으로 저장하지 않고, 이후 대화에서 재사용할 가능성이 있는 정보만 fact 후보로 추출한다. "
        "추출 대상은 사용자 선호, 일정, 학습 상태, 요리 취향, 반복 습관, 중요한 사건, 다음 대화에서 참조될 가능성이 있는 약속이다. "
        "단순 감탄, 일회성 잡담, assistant가 일반 지식을 설명한 문장은 기본적으로 장기기억에서 제외한다.",
    )
    add_callout(
        doc,
        "설계 의도",
        "이 단계는 Mem0의 salient memory extraction 개념을 따른다. 요약문 하나를 저장하는 방식보다 검색·갱신·분류가 가능한 atomic fact를 만드는 편이 장기 대화에서 유리하다.",
    )

    add_heading(doc, "3.3 기억 스키마", 2)
    schema_table = doc.add_table(rows=1, cols=3)
    hdr = schema_table.rows[0].cells
    hdr[0].text = "필드"
    hdr[1].text = "역할"
    hdr[2].text = "사용 이유"
    schema_rows = [
        ("content", "정제된 기억 문장", "원문이 아니라 장기적으로 재사용할 단위 사실"),
        ("summary_for_prompt", "프롬프트 삽입용 짧은 표현", "Realtime prompt token 절약"),
        ("memory_type", "preference, event, task, routine 등", "기억 종류별 검색과 평가"),
        ("scope", "shared, character_private, blocked", "공통/캐릭터별/차단 기억 분리"),
        ("owner_character_id", "study 또는 cooking", "캐릭터 전용 기억 접근 제어"),
        ("importance", "1~5 중요도", "프롬프트 선별 우선순위"),
        ("event_time, valid_until", "사건일과 유효기간", "시간 질문, 만료 판단"),
        ("validity_status", "current, outdated, uncertain", "오래되거나 불확실한 기억 제외"),
        ("confidence", "추출 신뢰도", "낮은 신뢰 기억의 우선순위 하향"),
        ("sensitivity", "low, normal, sensitive", "민감 정보 프롬프트 제외"),
        ("selection_status", "candidate, selected, parked, archived, blocked", "선별 대상과 보관 대상을 분리"),
    ]
    for row in schema_rows:
        cells = schema_table.add_row().cells
        for idx, text in enumerate(row):
            cells[idx].text = text
    set_table_width(schema_table, [3.4, 5.2, 7.8])
    style_table(schema_table)
    add_source_note(doc, "표 2. MindMate memory_facts 주요 스키마. A-MEM의 structured note 개념을 프로젝트 목적에 맞게 단순화하였다.")

    add_heading(doc, "3.4 캐릭터 범위 분류", 2)
    add_para(
        doc,
        "MindMate는 모든 기억을 한 저장소에 넣되, 실행 시에는 scope와 owner_character_id로 접근 범위를 나눈다. "
        "공통적으로 필요한 정보는 `shared`, 학습과 발표·과제 관련 기억은 `character_private + study`, 요리·식재료·레시피 관련 기억은 `character_private + cooking`으로 저장한다. "
        "민감하거나 프롬프트에 노출하면 안 되는 정보는 `blocked` 또는 `sensitive`로 표시해 실행 프롬프트에서 제외한다.",
    )
    for item in [
        "study 실행 프롬프트 = study system prompt + 사용자 프로필 + shared 기억 + study 기억",
        "cooking 실행 프롬프트 = cooking system prompt + 사용자 프로필 + shared 기억 + cooking 기억",
        "다른 캐릭터의 private memory는 recall과 prompt selection에서 기본 차단",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "3.5 기억 갱신: Mem0식 update operation의 변형", 2)
    add_para(
        doc,
        "새 fact가 추출되면 embedding을 생성하고, 같은 사용자와 같은 접근 범위에 있는 기존 기억 중 의미적으로 가까운 후보를 검색한다. "
        "그 후 LLM이 새 fact와 기존 후보를 비교해 ADD, UPDATE, NOOP, CONFLICT 중 하나를 선택한다. "
        "Mem0의 DELETE는 실제 삭제가 아니라 archived 처리로 변형했다. 이는 졸업작품 평가와 디버깅에서 왜 특정 기억이 제외되었는지 추적하기 위해서다.",
    )
    op_table = doc.add_table(rows=1, cols=4)
    hdr = op_table.rows[0].cells
    hdr[0].text = "판정"
    hdr[1].text = "조건"
    hdr[2].text = "DB 동작"
    hdr[3].text = "이유"
    ops = [
        ("ADD", "기존에 없는 새 정보", "새 memory_facts insert", "새 장기기억 추가"),
        ("UPDATE", "기존 정보를 더 정확하게 보완", "기존 기억 archived, 새 기억 insert", "최신 정보 우선"),
        ("NOOP", "이미 같은 정보가 존재", "insert 안 함", "중복 증가 방지"),
        ("CONFLICT", "기존 정보와 모순", "기존 기억 archived, 새 기억 insert", "삭제 대신 시간적 이력 보존"),
    ]
    for row in ops:
        cells = op_table.add_row().cells
        for idx, text in enumerate(row):
            cells[idx].text = text
    set_table_width(op_table, [2.1, 5.0, 4.4, 4.9])
    style_table(op_table)

    add_heading(doc, "3.6 기억 선별: 중요도·최신성·신뢰도·캐릭터 적합도", 2)
    add_para(
        doc,
        "프롬프트에는 모든 memory_facts를 넣지 않는다. Generative Agents의 retrieval scoring 개념을 참고해, 기억의 중요도, 최신성, 신뢰도, 캐릭터 적합도를 합산해 현재 section에 들어갈 기억을 선별한다. "
        "다만 논문의 relevance는 현재 query와의 의미 유사도 중심인 반면, MindMate의 section cache는 세션 시작 전에 사용되므로 active character와 domain tag 적합도를 더 강하게 반영한다.",
    )
    add_bullet(doc, "제외 규칙: validity_status=outdated, sensitivity=sensitive, scope=blocked, valid_until이 현재 날짜 이전인 기억, 다른 캐릭터의 private memory")
    add_bullet(doc, "점수 요소: importance, confidence, event_time 기준 recency, owner_character_id와 active_character_id 일치 여부, domain tag 적합도")
    add_bullet(doc, "저장 방식: 선택된 기억은 user_memory_sections.shared/study/cooking에 요약 section으로 저장")

    add_heading(doc, "3.7 Realtime read pipeline", 2)
    add_para(
        doc,
        "Realtime 세션을 시작할 때 서버는 현재 캐릭터의 system prompt, switch rule, 사용자 프로필, shared memory section, active character memory section을 조립해 memory-pack을 만든다. "
        "프롬프트에 포함되지 않은 세부 기억은 삭제되지 않으며, 사용자가 구체적인 과거 정보를 물을 때 `recall_memory` 도구를 통해 검색한다. "
        "사용자 발화가 현재 캐릭터 범위를 명확히 벗어나면 `switch_character` 도구를 통해 세션을 종료하고 다른 캐릭터 prompt와 memory-pack으로 재시작한다.",
    )

    add_heading(doc, "4. 알고리즘 형태 정리", 1)
    add_heading(doc, "4.1 Write pipeline", 2)
    steps = [
        "세션 종료 시 user/assistant turn을 raw_sessions에 저장한다.",
        "raw_text, session_date, active_character_id를 LLM extraction prompt에 넣는다.",
        "LLM은 장기적으로 의미 있는 fact 후보와 schema 값을 JSON으로 반환한다.",
        "각 fact에 embedding을 부여한다.",
        "동일 user, 동일 scope/owner 범위에서 유사 기존 기억을 top-k 검색한다.",
        "LLM update judge가 ADD/UPDATE/NOOP/CONFLICT를 판정한다.",
        "판정 결과에 따라 memory_facts를 insert하거나 기존 기억을 archived 처리한다.",
        "영향받은 shared/study/cooking section을 다시 선별해 user_memory_sections를 갱신한다.",
    ]
    for step in steps:
        add_number(doc, step)

    add_heading(doc, "4.2 Read pipeline", 2)
    steps = [
        "Realtime 시작 시 user_id와 active_character_id를 기준으로 memory-pack API를 호출한다.",
        "characters 테이블에서 현재 캐릭터 system prompt와 switch rule을 읽는다.",
        "users 테이블에서 사용자 프로필을 읽는다.",
        "user_memory_sections에서 shared section과 active character section만 읽는다.",
        "system prompt, profile, memory sections, tool rules를 하나의 Realtime instructions로 조립한다.",
        "대화 중 프롬프트에 없는 세부 과거정보가 필요하면 recall_memory를 호출한다.",
        "다른 캐릭터가 더 적합하면 switch_character로 새 세션을 시작한다.",
    ]
    for step in steps:
        add_number(doc, step)

    add_heading(doc, "5. 구현 매핑", 1)
    impl_table = doc.add_table(rows=1, cols=3)
    hdr = impl_table.rows[0].cells
    hdr[0].text = "모듈"
    hdr[1].text = "역할"
    hdr[2].text = "관련 기능"
    impl_rows = [
        ("server/memory.py", "기억 추출과 갱신", "extract_facts, store_facts, ADD/UPDATE/NOOP/CONFLICT, embedding retrieval"),
        ("server/character_memory.py", "캐릭터별 section 생성", "shared/study/cooking section build, memory-pack 조립"),
        ("server/memory_policy.py", "접근 정책과 선별 점수", "outdated/sensitive/blocked/other-private 제외, score 계산"),
        ("server/main.py", "API 연결", "/sessions, /extract, /memory-pack, /recall-detail"),
        ("server/schema.sql", "DB 구조", "raw_sessions, memory_facts, user_memory_sections, characters"),
        ("src/memory_server_client.py", "Realtime 클라이언트 연결", "세션 시작 memory-pack 주입, 세션 종료 raw session 저장"),
        ("src/tools.py", "Realtime function calling", "recall_memory, switch_character, list_tasks 등"),
    ]
    for row in impl_rows:
        cells = impl_table.add_row().cells
        for idx, text in enumerate(row):
            cells[idx].text = text
    set_table_width(impl_table, [4.2, 5.2, 7.0])
    style_table(impl_table)

    add_heading(doc, "6. 설계 정당성", 1)
    add_heading(doc, "6.1 왜 전체 대화 원문을 계속 넣지 않는가", 2)
    add_para(
        doc,
        "전체 대화 원문을 매번 context로 전달하는 방식은 구현은 단순하지만, 대화가 길어질수록 입력 토큰과 latency가 증가하고 관련 없는 정보가 현재 응답에 섞일 위험이 커진다. "
        "Mem0 논문도 full-context 방식과 비교해 선택적 memory extraction과 retrieval이 비용과 지연시간 측면에서 유리하다는 실험 결과를 제시한다. "
        "MindMate는 음성 대화 로봇이므로 응답 지연이 사용자 경험에 직접 영향을 주기 때문에, 실행 프롬프트에는 선별된 기억만 넣고 세부 기억은 필요 시 검색하는 구조가 더 적합하다.",
    )
    add_heading(doc, "6.2 왜 단순 요약이 아니라 fact로 저장하는가", 2)
    add_para(
        doc,
        "요약문 하나는 빠르게 만들 수 있지만, 특정 일정이 만료되었는지, 새 정보가 기존 기억을 갱신하는지, cooking 캐릭터가 접근해도 되는지 판단하기 어렵다. "
        "반면 fact 단위 저장은 각 기억에 시간, 중요도, 범위, 민감도, 신뢰도를 붙일 수 있어 검색과 갱신의 단위가 명확해진다. "
        "이는 A-MEM의 atomic note 관점과도 맞고, Mem0의 memory update operation을 적용하기에도 적합하다.",
    )
    add_heading(doc, "6.3 왜 캐릭터별 기억 분리가 필요한가", 2)
    add_para(
        doc,
        "MindMate의 study와 cooking은 단순 말투 차이가 아니라 서로 다른 작업 목적을 가진 캐릭터이다. "
        "학습 대화에서 요리 세부 기억이 계속 들어오면 프롬프트가 길어지고, 불필요한 연상이 늘어나며, 현재 작업의 답변 품질이 떨어질 수 있다. "
        "반대로 요리 캐릭터가 학습 진도 전체를 항상 읽을 필요도 없다. "
        "따라서 shared memory와 character_private memory를 분리하면 context 공간을 현재 역할에 맞게 사용할 수 있고, 캐릭터 전환 시에도 필요한 기억만 교체할 수 있다.",
    )
    add_heading(doc, "6.4 왜 삭제하지 않고 archived 처리하는가", 2)
    add_para(
        doc,
        "사용자의 기억은 시간에 따라 바뀔 수 있다. 예를 들어 지난주 일정은 현재 프롬프트에서 제외되어야 하지만, 나중에 사용자가 '그때 무엇을 하기로 했었지?'라고 물을 수 있다. "
        "또한 LLM이 잘못 판단했을 가능성을 검증하려면 어떤 기억이 왜 제외되었는지 추적할 수 있어야 한다. "
        "따라서 MindMate는 중복이나 충돌, 만료 기억을 물리적으로 삭제하지 않고 selection_status와 valid_until을 이용해 prompt selection에서 제외한다.",
    )

    add_heading(doc, "7. 평가 계획", 1)
    add_para(
        doc,
        "현재 단계에서 필요한 평가는 모델 성능을 일반 벤치마크로만 비교하는 것이 아니라, MindMate 설계가 실제로 기억 정확도, 토큰 사용량, latency, 캐릭터 오염 방지에 도움이 되는지 확인하는 것이다.",
    )
    eval_table = doc.add_table(rows=1, cols=4)
    hdr = eval_table.rows[0].cells
    hdr[0].text = "평가 항목"
    hdr[1].text = "비교 대상"
    hdr[2].text = "측정 지표"
    hdr[3].text = "의미"
    eval_rows = [
        ("기억 QA 정확도", "No memory / Simple summary / Full facts / MindMate", "정답률, LLM-as-a-Judge", "기억을 제대로 회상하는지"),
        ("시간 질문", "Simple RAG / MindMate", "날짜·만료 판단 정확도", "event_time, valid_until 설계 검증"),
        ("캐릭터 오염", "All-memory prompt / Character-scoped prompt", "다른 캐릭터 기억 노출률", "study/cooking 분리 효과"),
        ("토큰 효율", "Full raw context / Memory-pack", "prompt token 수", "프롬프트 절감 효과"),
        ("응답 지연", "Full raw context / section cache", "memory-pack 생성 시간, total latency", "Realtime 사용성"),
        ("갱신 품질", "단순 누적 / ADD-UPDATE-NOOP-CONFLICT", "중복률, 충돌 처리 정확도", "memory_facts 품질"),
    ]
    for row in eval_rows:
        cells = eval_table.add_row().cells
        for idx, text in enumerate(row):
            cells[idx].text = text
    set_table_width(eval_table, [3.3, 4.8, 3.8, 4.5])
    style_table(eval_table)

    add_heading(doc, "8. 현재 한계와 개선 방향", 1)
    for item in [
        "현재 캐릭터는 study와 cooking 두 개로 제한되어 있어, 실제 로봇 사용 시 돌봄·일정·건강·가족 대화 등 추가 캐릭터가 필요할 수 있다.",
        "A-MEM의 link generation이나 graph memory를 완전히 구현한 것은 아니며, 현재는 PostgreSQL/pgvector 기반 유사도 검색과 section cache 중심으로 단순화했다.",
        "LLM 기반 추출과 갱신 판단은 항상 일관적이지 않을 수 있으므로, 추후에는 rule-based validation, human confirmation, regression test set을 결합해야 한다.",
        "민감정보 처리와 기억 삭제 요청에 대한 사용자 제어 UI가 아직 충분하지 않다.",
        "평가 데이터는 현재 프로젝트용 시나리오 중심이므로, LoCoMo식 장기 대화 QA와 자체 음성 대화 로그를 결합한 더 체계적인 평가가 필요하다.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "9. 결론", 1)
    add_para(
        doc,
        "MindMate의 장기기억 시스템은 대화 원문을 그대로 이어붙이는 방식이 아니라, 세션 종료 후 의미 있는 기억을 구조화된 fact로 추출하고, 기존 기억과의 관계를 판단해 갱신하며, 현재 캐릭터에 필요한 기억만 Realtime 실행 프롬프트에 반영하는 구조이다. "
        "이 방식은 Mem0의 memory extraction/update, Generative Agents의 memory stream과 중요도 기반 retrieval, A-MEM의 구조화된 note와 memory evolution 개념을 Realtime 음성 로봇 환경에 맞게 조합한 것이다. "
        "결과적으로 MindMate는 API의 대화 상태 연결 기능을 넘어, 사용자와 캐릭터의 관계를 장기간 유지할 수 있는 애플리케이션 수준의 memory layer를 구현하는 것을 목표로 한다.",
    )

    add_heading(doc, "참고문헌", 1)
    refs = [
        "[1] Joon Sung Park, Joseph C. O'Brien, Carrie J. Cai, Meredith Ringel Morris, Percy Liang, Michael S. Bernstein. Generative Agents: Interactive Simulacra of Human Behavior. UIST 2023 / arXiv:2304.03442. https://arxiv.org/abs/2304.03442",
        "[2] Prateek Chhikara, Dev Khant, Saket Aryan, Taranjeet Singh, Deshraj Yadav. Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory. arXiv:2504.19413, 2025. https://arxiv.org/abs/2504.19413",
        "[3] Wujiang Xu, Zujie Liang, Kai Mei, Hang Gao, Juntao Tan, Yongfeng Zhang. A-MEM: Agentic Memory for LLM Agents. arXiv:2502.12110, 2025. https://arxiv.org/abs/2502.12110",
        "[4] Adyasha Maharana, Dong-Ho Lee, Sergey Tulyakov, Mohit Bansal, Francesco Barbieri, Yuwei Fang. Evaluating Very Long-Term Conversational Memory of LLM Agents. ACL 2024 / arXiv:2402.17753. https://arxiv.org/abs/2402.17753",
        "[5] OpenAI. Conversation state guide. https://developers.openai.com/api/docs/guides/conversation-state",
        "[6] OpenAI. Realtime model documentation. https://developers.openai.com/api/docs/models/gpt-realtime",
        "[7] Google AI for Developers. Gemini API text generation and multi-turn chat documentation. https://ai.google.dev/gemini-api/docs/text-generation",
    ]
    for ref in refs:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        run = p.add_run(ref)
        set_run_font(run, 9.2, None, INK)

    doc.core_properties.title = "MindMate 장기기억 시스템 설계 방법론 초안"
    doc.core_properties.subject = "Realtime API 기반 음성 로봇의 캐릭터 범위 장기기억 계층"
    doc.core_properties.author = "MindMate / Codex draft"
    doc.core_properties.keywords = "LLM memory, Realtime API, Mem0, Generative Agents, A-MEM"
    doc.save(DOCX_PATH)


if __name__ == "__main__":
    build_doc()
    print(DOCX_PATH)
