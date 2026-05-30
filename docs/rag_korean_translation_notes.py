from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


OUTPUT = "docs/RAG_논문_한국어_번역_해설.pdf"
FONT = "C:/Windows/Fonts/malgun.ttf"
BOLD_FONT = "C:/Windows/Fonts/malgunbd.ttf"


pdfmetrics.registerFont(TTFont("Malgun", FONT))
pdfmetrics.registerFont(TTFont("Malgun-Bold", BOLD_FONT))


def p(text, style):
    return Paragraph(text, style)


def bullets(items, style):
    return ListFlowable(
        [ListItem(Paragraph(item, style), leftIndent=8) for item in items],
        bulletType="bullet",
        start="circle",
        leftIndent=16,
        bulletFontName="Malgun",
        bulletFontSize=8,
    )


def numbered(items, style):
    return ListFlowable(
        [ListItem(Paragraph(item, style), leftIndent=10) for item in items],
        bulletType="1",
        leftIndent=18,
        bulletFontName="Malgun",
        bulletFontSize=9,
    )


def add_page_number(canvas, doc):
    canvas.saveState()
    canvas.setFont("Malgun", 8)
    canvas.setFillColor(colors.HexColor("#666666"))
    canvas.drawRightString(200 * mm, 10 * mm, f"{doc.page}")
    canvas.restoreState()


styles = getSampleStyleSheet()
styles.add(
    ParagraphStyle(
        name="KTitle",
        parent=styles["Title"],
        fontName="Malgun-Bold",
        fontSize=22,
        leading=30,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#1f2937"),
        spaceAfter=8,
    )
)
styles.add(
    ParagraphStyle(
        name="KSubtitle",
        parent=styles["Normal"],
        fontName="Malgun",
        fontSize=10,
        leading=15,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#4b5563"),
        spaceAfter=18,
    )
)
styles.add(
    ParagraphStyle(
        name="KH1",
        parent=styles["Heading1"],
        fontName="Malgun-Bold",
        fontSize=15,
        leading=22,
        textColor=colors.HexColor("#111827"),
        spaceBefore=8,
        spaceAfter=8,
    )
)
styles.add(
    ParagraphStyle(
        name="KH2",
        parent=styles["Heading2"],
        fontName="Malgun-Bold",
        fontSize=12,
        leading=18,
        textColor=colors.HexColor("#374151"),
        spaceBefore=6,
        spaceAfter=5,
    )
)
styles.add(
    ParagraphStyle(
        name="KBody",
        parent=styles["BodyText"],
        fontName="Malgun",
        fontSize=9.4,
        leading=15,
        alignment=TA_LEFT,
        spaceAfter=6,
    )
)
styles.add(
    ParagraphStyle(
        name="KSmall",
        parent=styles["BodyText"],
        fontName="Malgun",
        fontSize=8,
        leading=12,
        textColor=colors.HexColor("#4b5563"),
        spaceAfter=5,
    )
)
styles.add(
    ParagraphStyle(
        name="KCallout",
        parent=styles["BodyText"],
        fontName="Malgun-Bold",
        fontSize=9.4,
        leading=15,
        textColor=colors.HexColor("#111827"),
        backColor=colors.HexColor("#eef2ff"),
        borderColor=colors.HexColor("#c7d2fe"),
        borderWidth=0.5,
        borderPadding=7,
        spaceBefore=6,
        spaceAfter=8,
    )
)


story = []

story.append(p("Retrieval-Augmented Generation 논문 한국어 번역·해설 노트", styles["KTitle"]))
story.append(
    p(
        "Patrick Lewis et al., “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks”, arXiv:2005.11401v4, 2021-04-12",
        styles["KSubtitle"],
    )
)
story.append(
    p(
        "이 문서는 원문 전체의 직역본이 아니라, 논문을 이해하기 위한 한국어 번역 요약과 해설입니다. 핵심 주장, 모델 구조, 수식의 의미, 실험 결과, 한계를 중심으로 재구성했습니다.",
        styles["KCallout"],
    )
)

story.append(p("1. 한 문장 요약", styles["KH1"]))
story.append(
    p(
        "RAG는 사전학습 언어모델이 내부 파라미터에 저장한 지식만으로 답을 만들게 하지 않고, 위키피디아 같은 외부 문서 저장소에서 관련 문서를 검색한 뒤 그 문서를 함께 조건으로 넣어 답을 생성하는 방법입니다.",
        styles["KBody"],
    )
)
story.append(
    bullets(
        [
            "문제의식: 큰 언어모델은 사실 지식을 어느 정도 기억하지만, 최신 지식 반영, 근거 확인, 환각 감소에는 약점이 있습니다.",
            "해결 방향: 검색기(retriever)와 생성기(generator)를 하나의 확률 모델처럼 결합합니다.",
            "핵심 결과: 오픈도메인 QA, 추상적 QA, Jeopardy 질문 생성, 사실 검증에서 BART 단독 모델보다 더 사실적이고 구체적인 출력을 보였습니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("2. 초록 핵심 번역", styles["KH1"]))
story.append(
    p(
        "논문의 초록은 다음 메시지를 담고 있습니다. 대형 사전학습 언어모델은 파라미터 안에 사실 지식을 저장하고 여러 NLP 작업에서 좋은 성능을 내지만, 지식을 정확히 접근하고 조작하는 능력은 제한적입니다. 또한 모델이 왜 그런 판단을 했는지 근거를 제시하거나, 세상이 바뀌었을 때 지식을 갱신하는 일도 쉽지 않습니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "저자들은 이를 보완하기 위해 사전학습 seq2seq 모델을 ‘파라미터형 메모리’로, 위키피디아 dense vector index를 ‘비파라미터형 메모리’로 사용하는 RAG 모델을 제안합니다. 모델은 입력에 대해 문서를 검색하고, 검색된 문서를 잠재 변수처럼 다루며, 여러 문서에 대한 생성 확률을 합산해 최종 출력을 만듭니다.",
        styles["KBody"],
    )
)

story.append(p("3. 배경: 왜 RAG가 필요한가", styles["KH1"]))
story.append(
    bullets(
        [
            "<b>파라미터형 지식의 장점</b>: 모델이 학습 중 압축해 둔 지식으로 빠르게 답을 생성할 수 있습니다.",
            "<b>파라미터형 지식의 단점</b>: 특정 사실을 어디서 얻었는지 확인하기 어렵고, 지식 갱신이 모델 재학습에 가깝습니다.",
            "<b>검색 기반 지식의 장점</b>: 외부 문서를 바꾸거나 추가하면 지식을 갱신할 수 있고, 사용한 근거 문서를 사람이 확인할 수 있습니다.",
            "<b>RAG의 목표</b>: 언어모델의 생성 능력과 검색 시스템의 근거 접근 능력을 한 모델 안에서 결합하는 것입니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("4. 모델 구조", styles["KH1"]))
story.append(
    p(
        "RAG는 크게 두 부분으로 구성됩니다. 첫째, 입력 x에 대해 관련 문서 z를 찾는 검색기 pη(z|x)입니다. 둘째, 입력 x와 문서 z를 함께 보고 출력 y를 생성하는 생성기 pθ(y|x,z)입니다.",
        styles["KBody"],
    )
)
story.append(
    bullets(
        [
            "<b>검색기</b>: DPR(Dense Passage Retriever)를 사용합니다. 질문 인코더와 문서 인코더가 각각 dense vector를 만들고, 내적이 큰 문서를 top-K로 찾습니다.",
            "<b>문서 메모리</b>: 위키피디아 문서 조각을 dense vector index로 만들어 둔 비파라미터형 메모리입니다.",
            "<b>생성기</b>: BART-large를 사용합니다. 입력과 검색 문서를 이어 붙여 encoder-decoder 모델에 넣고 답을 생성합니다.",
            "<b>학습</b>: 정답 문서 supervision 없이, 최종 정답 y의 likelihood를 높이는 방향으로 검색기 query encoder와 생성기를 함께 fine-tuning합니다. 문서 인코더와 index는 고정합니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("5. 두 가지 RAG 변형", styles["KH1"]))
data = [
    ["구분", "RAG-Sequence", "RAG-Token"],
    ["아이디어", "하나의 출력 전체가 같은 검색 문서에 의존한다고 봄", "출력 토큰마다 다른 문서에 의존할 수 있다고 봄"],
    ["확률 해석", "문서별 전체 문장 생성 확률을 계산한 뒤 문서 확률로 가중합", "각 토큰 단계마다 문서별 토큰 확률을 가중합"],
    ["강점", "단순하고 QA처럼 한 근거가 중요한 작업에 잘 맞음", "여러 근거를 조합해 긴 출력을 만들 때 유리할 수 있음"],
]
table = Table(data, colWidths=[27 * mm, 72 * mm, 72 * mm])
table.setStyle(
    TableStyle(
        [
            ("FONT", (0, 0), (-1, -1), "Malgun"),
            ("FONT", (0, 0), (-1, 0), "Malgun-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("LEADING", (0, 0), (-1, -1), 11),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
        ]
    )
)
story.append(table)
story.append(Spacer(1, 6))
story.append(
    p(
        "수식을 직관적으로 읽으면, RAG는 ‘검색된 문서가 무엇인지 확신할 수 없으므로, top-K 문서 각각을 근거로 답을 만들어 보고 그 가능성을 합친다’는 모델입니다. 검색 문서는 관측된 정답 라벨이 아니라 잠재 변수로 취급됩니다.",
        styles["KBody"],
    )
)

story.append(PageBreak())
story.append(p("6. 실험 작업과 평가", styles["KH1"]))
story.append(
    numbered(
        [
            "<b>오픈도메인 QA</b>: Natural Questions, TriviaQA, WebQuestions, CuratedTrec에서 짧은 정답을 생성합니다.",
            "<b>추상적 QA</b>: MS-MARCO에서 문서 내용을 바탕으로 자연어 답변을 생성합니다.",
            "<b>Jeopardy 질문 생성</b>: 답 엔티티가 주어졌을 때 그 답을 유도하는 사실 기반 질문을 만듭니다.",
            "<b>사실 검증</b>: FEVER에서 주장이 supports/refutes/not enough info 중 무엇인지 분류합니다. 이때 label을 하나의 짧은 출력 토큰처럼 생성하게 합니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("7. 주요 결과 번역·해설", styles["KH1"]))
story.append(
    p(
        "오픈도메인 QA에서 RAG는 당시 여러 데이터셋에서 강한 성능을 보였습니다. 특히 RAG-Sequence는 Natural Questions 44.5, TriviaQA-Wiki 68.0, WebQuestions 45.2, CuratedTrec 52.2를 기록했습니다. 논문은 이 결과를 두고, 재순위화기나 추출형 reader 없이도 생성 방식으로 높은 성능을 낼 수 있음을 강조합니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "MS-MARCO에서는 RAG-Sequence가 BART보다 BLEU와 ROUGE-L에서 더 높았습니다. 저자들은 RAG가 BART보다 환각이 적고 사실적으로 맞는 답을 더 자주 생성한다고 관찰했습니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "Jeopardy 질문 생성에서는 RAG-Token이 특히 강했습니다. 인간 평가에서 평가자들은 BART가 더 사실적이라고 본 경우보다 RAG가 더 사실적이라고 본 경우를 훨씬 많이 선택했습니다. 저자들은 Jeopardy 질문이 여러 사실을 결합해야 하므로, 토큰마다 다른 문서를 활용할 수 있는 RAG-Token이 유리할 수 있다고 해석합니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "FEVER 사실 검증에서는 RAG가 복잡한 전용 파이프라인보다 약간 낮지만 경쟁력 있는 점수를 보였습니다. 중요한 점은 RAG가 중간 증거 문서에 대한 supervision 없이 claim-label 쌍만으로 학습했다는 것입니다.",
        styles["KBody"],
    )
)

story.append(p("8. 직관적 예시", styles["KH1"]))
story.append(
    p(
        "질문이 ‘중이(middle ear)를 정의하라’라고 합시다. 일반 생성 모델은 훈련 중 배운 기억만으로 답을 만들어야 합니다. 반면 RAG는 먼저 위키피디아에서 middle ear 관련 문서를 검색하고, 그 문서의 ‘tympanic cavity’, ‘ossicles’ 같은 단서를 함께 보고 답을 생성합니다. 따라서 정답이 모델 파라미터에 완벽히 저장되어 있지 않아도 외부 문서가 답 생성에 기여할 수 있습니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "다만 RAG가 검색한 문서가 항상 정답이라는 뜻은 아닙니다. 검색 결과가 엉뚱하면 생성도 흔들릴 수 있고, 생성기가 검색 문서를 무시하고 파라미터 기억에 의존할 수도 있습니다.",
        styles["KBody"],
    )
)

story.append(p("9. 논문의 핵심 기여", styles["KH1"]))
story.append(
    bullets(
        [
            "검색과 생성을 결합한 범용 fine-tuning recipe를 제시했습니다.",
            "검색 문서를 잠재 변수로 보고 marginalization하는 확률적 관점을 명확히 했습니다.",
            "RAG-Sequence와 RAG-Token이라는 두 변형을 비교했습니다.",
            "QA뿐 아니라 생성, 사실 검증 같은 다양한 지식집약 작업에 적용했습니다.",
            "외부 메모리를 교체하면 모델 지식을 갱신할 수 있음을 보여 주었습니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("10. 한계와 주의점", styles["KH1"]))
story.append(
    bullets(
        [
            "<b>검색 품질 의존성</b>: 좋은 문서가 top-K 안에 없으면 생성기가 정답을 만들기 어렵습니다.",
            "<b>근거 사용의 불투명성</b>: 문서를 검색했다고 해서 생성된 모든 토큰이 실제로 그 문서에 근거한다는 보장은 없습니다.",
            "<b>계산 비용</b>: 검색 index와 생성 모델을 함께 쓰므로 단독 seq2seq 모델보다 시스템이 무겁습니다.",
            "<b>최신성 문제의 완전 해결은 아님</b>: 외부 index를 바꿀 수 있다는 장점은 있지만, 검색기와 생성기가 새 도메인에 잘 맞는지는 별도 검증이 필요합니다.",
            "<b>평가 지표 한계</b>: BLEU, ROUGE, label accuracy만으로 사실성이나 근거 충실성을 완전히 측정하기 어렵습니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("11. 오늘날 LLM 관점에서의 의미", styles["KH1"]))
story.append(
    p(
        "현재 많이 쓰이는 RAG 애플리케이션은 이 논문의 이름을 그대로 물려받았지만, 구현 방식은 더 실용적으로 바뀐 경우가 많습니다. 예를 들어 기업 문서를 chunking하고 embedding index에 넣은 뒤, 질문과 가까운 문서를 찾아 프롬프트에 붙여 LLM에 답하게 하는 방식이 흔합니다. 이 논문은 그런 실무형 RAG의 이론적 출발점 중 하나로 볼 수 있습니다.",
        styles["KBody"],
    )
)
story.append(
    p(
        "다만 논문 속 RAG는 단순 프롬프트 조립이 아니라 retriever와 generator를 end-to-end로 fine-tuning하는 모델입니다. 따라서 실무에서 말하는 ‘RAG 시스템’과 논문에서 말하는 ‘RAG 모델’은 같은 문제의식을 공유하지만, 학습 방식과 배포 구조가 다를 수 있습니다.",
        styles["KBody"],
    )
)

story.append(p("12. 읽을 때 잡아야 할 키워드", styles["KH1"]))
story.append(
    bullets(
        [
            "<b>Parametric memory</b>: 모델 파라미터 안에 저장된 지식입니다.",
            "<b>Non-parametric memory</b>: 위키피디아 index처럼 외부에서 교체·확장 가능한 지식 저장소입니다.",
            "<b>DPR</b>: 질문과 문서를 dense vector로 바꿔 비슷한 문서를 찾는 검색기입니다.",
            "<b>MIPS</b>: 내적이 가장 큰 벡터를 빠르게 찾는 검색 문제입니다.",
            "<b>Marginalization</b>: 어떤 문서가 진짜 근거인지 모르므로 여러 후보 문서의 가능성을 합산하는 절차입니다.",
            "<b>Hallucination</b>: 모델이 사실처럼 보이지만 근거 없는 내용을 생성하는 현상입니다.",
        ],
        styles["KBody"],
    )
)

story.append(p("13. 빠른 복습 질문", styles["KH1"]))
story.append(
    numbered(
        [
            "RAG가 파라미터형 메모리와 비파라미터형 메모리를 함께 쓰는 이유는 무엇인가?",
            "RAG-Sequence와 RAG-Token의 차이는 무엇이며, 어떤 작업에서 각각 유리할 수 있는가?",
            "검색된 문서를 잠재 변수로 본다는 말은 무슨 뜻인가?",
            "RAG가 환각을 줄일 수 있는 이유와, 그래도 환각이 남을 수 있는 이유는 무엇인가?",
            "논문 속 end-to-end fine-tuned RAG와 실무형 프롬프트 기반 RAG는 어떻게 다른가?",
        ],
        styles["KBody"],
    )
)

story.append(p("출처", styles["KH1"]))
story.append(
    p(
        "원문: Patrick Lewis et al., “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks”, arXiv:2005.11401v4. https://arxiv.org/pdf/2005.11401",
        styles["KSmall"],
    )
)

doc = SimpleDocTemplate(
    OUTPUT,
    pagesize=A4,
    rightMargin=18 * mm,
    leftMargin=18 * mm,
    topMargin=17 * mm,
    bottomMargin=16 * mm,
)
doc.build(story, onFirstPage=add_page_number, onLaterPages=add_page_number)
print(OUTPUT)
