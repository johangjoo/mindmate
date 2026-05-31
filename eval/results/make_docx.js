const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  AlignmentType, LevelFormat, HeadingLevel, BorderStyle, WidthType,
  ShadingType, PageBreak, PageNumber, Header, Footer,
} = require("docx");

const D = JSON.parse(fs.readFileSync(__dirname + "/_docx_data.json", "utf-8"));
const T2 = D.summary.T2, T3 = D.summary.T3;
const nf = (n) => (n == null ? "-" : n.toLocaleString("en-US"));

// ── 공통 스타일 헬퍼 ──────────────────────────────────────────
const CW = 9360; // content width (US Letter, 1" margins)
const border = { style: BorderStyle.SINGLE, size: 1, color: "BBBBBB" };
const borders = { top: border, bottom: border, left: border, right: border };
const cellMargins = { top: 60, bottom: 60, left: 110, right: 110 };

function cell(text, { w, head = false, bold = false, fill, align } = {}) {
  return new TableCell({
    borders,
    width: { size: w, type: WidthType.DXA },
    margins: cellMargins,
    shading: fill ? { fill, type: ShadingType.CLEAR } : undefined,
    children: String(text).split("\n").map((line) =>
      new Paragraph({
        alignment: align || AlignmentType.LEFT,
        children: [new TextRun({ text: line, bold: head || bold, size: head ? 19 : 19 })],
      })
    ),
  });
}
function row(cells) { return new TableRow({ children: cells }); }
function table(colWidths, rows) {
  return new Table({ width: { size: CW, type: WidthType.DXA }, columnWidths: colWidths, rows });
}
function h1(t) { return new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(t)] }); }
function h2(t) { return new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(t)] }); }
function p(t, opts = {}) { return new Paragraph({ spacing: { after: 120 }, children: [new TextRun({ text: t, ...opts })] }); }
function bullet(t, opts = {}) {
  return new Paragraph({ numbering: { reference: "b", level: 0 }, spacing: { after: 40 },
    children: [new TextRun({ text: t, ...opts })] });
}
function code(t) {
  return new Paragraph({ spacing: { after: 30 },
    shading: { fill: "F4F4F4", type: ShadingType.CLEAR },
    children: [new TextRun({ text: t, font: "Consolas", size: 16 })] });
}

// ── 본문 ──────────────────────────────────────────────────────
const children = [];

// 표지 영역
children.push(new Paragraph({ spacing: { after: 80 },
  children: [new TextRun({ text: "MindMate 장기기억 시스템", bold: true, size: 40 })] }));
children.push(new Paragraph({ spacing: { after: 240 },
  children: [new TextRun({ text: "압축 메모리 프롬프트 효과 측정 — 실험 결과 보고", size: 26, color: "555555" })] }));
children.push(bullet(`데이터: ${D.source}`));
children.push(bullet(`대상 사용자: ${D.user} (한 인물의 39개 세션 대화)`));
children.push(bullet("모델: 생성·채점 모두 gpt-5.5 / 채점: LLM-as-judge 부분점수(0.0~1.0)"));
children.push(bullet("측정 구조: 멀티턴 — 원문/정리본을 한 번 깔고 질문 10개를 대화처럼 이어감"));

// 1. 실험 개요
children.push(h1("1. 실험 개요"));
children.push(p("LongMemEval은 한 사용자의 여러 세션 대화가 쌓였을 때, 관련 없는 대화(noise) 사이에서 필요한 정보를 정확히 떠올리는 능력을 보는 벤치마크다. 본 실험은 그중 한 인물(39세션)을 골라 두 가지 방식을 비교한다."));
children.push(table([1400, 7960], [
  row([cell("조건", { w: 1400, head: true, fill: "D5E8F0" }), cell("LLM에 넣는 것", { w: 7960, head: true, fill: "D5E8F0" })]),
  row([cell("T2", { w: 1400, bold: true }), cell("원문 전부 주입 — 39세션 대화 전체 (baseline · 상한선)", { w: 7960 })]),
  row([cell("T3", { w: 1400, bold: true }), cell("우리 시스템이 정제·압축한 메모리 프롬프트만 주입", { w: 7960 })]),
]));

// 2. 입력 규모
children.push(h1("2. 입력 규모 — 원문 vs 우리 압축"));
children.push(table([3120, 3120, 3120], [
  row([cell("", { w: 3120, head: true, fill: "D5E8F0" }), cell("T2 (원문 전부)", { w: 3120, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }), cell("T3 (우리 압축본)", { w: 3120, head: true, fill: "D5E8F0", align: AlignmentType.CENTER })]),
  row([cell("원문/프롬프트 글자수", { w: 3120 }), cell(nf(D.t2_chars) + " 자", { w: 3120, align: AlignmentType.CENTER }), cell(nf(D.t3_chars) + " 자", { w: 3120, align: AlignmentType.CENTER })]),
  row([cell("첫 프롬프트 토큰", { w: 3120 }), cell(nf(T2.first_prompt_tok), { w: 3120, align: AlignmentType.CENTER, bold: true }), cell(nf(T3.first_prompt_tok), { w: 3120, align: AlignmentType.CENTER, bold: true })]),
]));
children.push(p(`→ 대화를 시작할 때(첫 프롬프트) 원문은 ${nf(T2.first_prompt_tok)} 토큰, 우리 압축본은 ${nf(T3.first_prompt_tok)} 토큰. 약 ${Math.round(T2.first_prompt_tok / T3.first_prompt_tok)}배 차이.`, { bold: true }));

// 3. 핵심 결과 표
children.push(h1("3. 핵심 결과 — 첫 프롬프트 · 질답 토큰 · 점수"));
children.push(table([2400, 2280, 2280, 2400], [
  row([
    cell("항목", { w: 2400, head: true, fill: "D5E8F0" }),
    cell("T2 (원문)", { w: 2280, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
    cell("T3 (압축본)", { w: 2280, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
    cell("비고", { w: 2400, head: true, fill: "D5E8F0" }),
  ]),
  row([
    cell("① 첫 프롬프트 토큰", { w: 2400 }),
    cell(nf(T2.first_prompt_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell(nf(T3.first_prompt_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell("원문/정리본 1회", { w: 2400 }),
  ]),
  row([
    cell("② 질답 새 입력 (질문2~끝)", { w: 2400 }),
    cell(nf(T2.qa_new_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell(nf(T3.qa_new_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell("캐시 제외 실입력", { w: 2400 }),
  ]),
  row([
    cell("   답변 토큰 합", { w: 2400 }),
    cell(nf(T2.answer_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell(nf(T3.answer_tok), { w: 2280, align: AlignmentType.CENTER }),
    cell("", { w: 2400 }),
  ]),
  row([
    cell("③ 점수", { w: 2400, bold: true }),
    cell(`${T2.score.toFixed(1)}/${T2.total} (${Math.round(T2.score / T2.total * 100)}%)`, { w: 2280, align: AlignmentType.CENTER, bold: true, fill: "EAF3E0" }),
    cell(`${T3.score.toFixed(1)}/${T3.total} (${Math.round(T3.score / T3.total * 100)}%)`, { w: 2280, align: AlignmentType.CENTER, bold: true, fill: "EAF3E0" }),
    cell("부분점수 합", { w: 2400 }),
  ]),
  row([
    cell("추정 비용 (USD)", { w: 2400 }),
    cell("$" + T2.cost.toFixed(4), { w: 2280, align: AlignmentType.CENTER }),
    cell("$" + T3.cost.toFixed(4), { w: 2280, align: AlignmentType.CENTER }),
    cell(`T2가 약 ${Math.round(T2.cost / T3.cost)}배`, { w: 2400 }),
  ]),
]));
children.push(p("읽는 법", { bold: true }));
children.push(bullet("T2는 첫 질문에 원문을 통째로 깔고(① 큰 값), 이후엔 그 원문이 프롬프트 캐시에 적중하여 질문당 새로 드는 입력(②)이 작아진다."));
children.push(bullet("T3는 정리본이 작아 ①이 처음부터 작다. 본질적 차이는 ‘첫 프롬프트’에서 드러난다."));
children.push(bullet("질문이 연속일 땐 캐싱 덕에 T2의 ②가 작지만, 띄엄띄엄 쓰거나 기억이 길게 누적되면 캐시가 만료·팽창하여 T2가 매번 ①을 다시 부담한다."));

children.push(new Paragraph({ children: [new PageBreak()] }));

// 4. 질문별 토큰 추이 (T2)
children.push(h1("4. 질문별 토큰 — 캐싱 동작 확인"));
children.push(p("T2: 첫 질문에 원문 전체가 들어가고(102,899), 이후 질문은 원문이 캐시되어 ‘새로 드는 입력’만 소량 발생한다.", {}));
const t2rows = [row([
  cell("질문", { w: 1560, head: true, fill: "D5E8F0" }),
  cell("입력 토큰", { w: 1950, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
  cell("캐시", { w: 1950, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
  cell("새 입력", { w: 1950, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
  cell("점수", { w: 1950, head: true, fill: "D5E8F0", align: AlignmentType.CENTER }),
])];
for (const r of D.rows) {
  t2rows.push(row([
    cell(r.qid, { w: 1560 }),
    cell(nf(r.T2_ptok), { w: 1950, align: AlignmentType.CENTER }),
    cell(nf(r.T2_ptok - r.T2_new), { w: 1950, align: AlignmentType.CENTER }),
    cell(nf(r.T2_new), { w: 1950, align: AlignmentType.CENTER }),
    cell(r.T2_score.toFixed(2), { w: 1950, align: AlignmentType.CENTER }),
  ]));
}
children.push(table([1560, 1950, 1950, 1950, 1950], t2rows));

// 5. 문항별 상세 (질문/정답/답변)
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1("5. 문항별 상세 (질문 · 정답 · 답변)"));
for (const r of D.rows) {
  children.push(h2(`[${r.qid}] (${r.type})`));
  children.push(bullet(`질문: ${r.question}`));
  children.push(bullet(`정답: ${r.answer}`));
  if (r.grading_note) children.push(bullet(`채점 기준: ${r.grading_note}`));
  children.push(p(`T2 — 점수 ${r.T2_score.toFixed(2)}`, { bold: true }));
  children.push(code((r.T2_ans || "").trim() || "(없음)"));
  children.push(p(`T3 — 점수 ${r.T3_score.toFixed(2)}`, { bold: true }));
  children.push(code((r.T3_ans || "").trim() || "(없음)"));
}

// 6. 우리 압축 프롬프트 전문
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1("6. 우리 시스템이 만든 압축 메모리 프롬프트 (T3 입력 전문)"));
children.push(p(`총 ${nf(D.t3_chars)}자 / ${nf(T3.first_prompt_tok)} 토큰. 원문 39세션을 정제·압축한 결과.`, { italics: true }));
for (const line of D.t3_prompt.split("\n")) {
  children.push(code(line || " "));
}

// 7. 결론
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1("7. 결론"));
children.push(bullet(`정확도: 우리 압축본(T3)은 원문 전부(T2)의 ${Math.round(T3.score / T3.total * 100)}%를, 정리본 한 줌(${nf(T3.first_prompt_tok)} 토큰)으로 유지했다. 잡음 세션을 버리고 핵심을 보존.`, {}));
children.push(bullet(`효율: 대화 시작 시 첫 프롬프트가 ${nf(T2.first_prompt_tok)} → ${nf(T3.first_prompt_tok)} 토큰으로 약 ${Math.round(T2.first_prompt_tok / T3.first_prompt_tok)}배 작다. 추정 총비용은 T2가 T3의 약 ${Math.round(T2.cost / T3.cost)}배.`, {}));
children.push(bullet("프롬프트 캐싱은 질문이 짧은 시간에 몰릴 때만 T2를 구해준다. 실제 동반자처럼 띄엄띄엄 쓰거나 기억이 길게 누적되면 원문 주입은 비용이 폭증하지만, 우리 압축은 항상 일정한 크기를 유지한다.", {}));
children.push(bullet("개선 여지: T3가 놓친 문항(집값·TV)은 추출·압축 과정에서 해당 사실이 누락된 경우다. 숫자·고유명사 사실의 보존을 강화하면 회복 가능하다.", {}));

// ── 문서 조립 ─────────────────────────────────────────────────
const doc = new Document({
  styles: {
    default: { document: { run: { font: "맑은 고딕", size: 20 } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 30, bold: true, font: "맑은 고딕", color: "1F4E79" },
        paragraph: { spacing: { before: 280, after: 160 }, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 24, bold: true, font: "맑은 고딕", color: "2E75B6" },
        paragraph: { spacing: { before: 180, after: 100 }, outlineLevel: 1 } },
    ],
  },
  numbering: { config: [
    { reference: "b", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT,
      style: { paragraph: { indent: { left: 560, hanging: 280 } } } }] },
  ] },
  sections: [{
    properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER,
      children: [new TextRun("MindMate 장기기억 실험 — "), new TextRun({ children: [PageNumber.CURRENT] })] })] }) },
    children,
  }],
});

Packer.toBuffer(doc).then((buf) => {
  fs.writeFileSync(__dirname + "/MindMate_장기기억_실험결과.docx", buf);
  console.log("생성 완료: MindMate_장기기억_실험결과.docx");
});
