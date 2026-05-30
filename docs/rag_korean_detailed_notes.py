# -*- coding: utf-8 -*-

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


OUTPUT = "docs/RAG_논문_섹션별_정밀_한국어_해설.pdf"
FONT = "C:/Windows/Fonts/malgun.ttf"
BOLD_FONT = "C:/Windows/Fonts/malgunbd.ttf"


pdfmetrics.registerFont(TTFont("Malgun", FONT))
pdfmetrics.registerFont(TTFont("Malgun-Bold", BOLD_FONT))


styles = getSampleStyleSheet()


def add_style(name, parent, **kwargs):
    styles.add(ParagraphStyle(name=name, parent=styles[parent], **kwargs))


add_style(
    "KTitle",
    "Title",
    fontName="Malgun-Bold",
    fontSize=21,
    leading=29,
    alignment=TA_CENTER,
    textColor=colors.HexColor("#111827"),
    spaceAfter=8,
)
add_style(
    "KSubtitle",
    "Normal",
    fontName="Malgun",
    fontSize=9,
    leading=14,
    alignment=TA_CENTER,
    textColor=colors.HexColor("#4b5563"),
    spaceAfter=18,
)
add_style(
    "KH1",
    "Heading1",
    fontName="Malgun-Bold",
    fontSize=14,
    leading=20,
    textColor=colors.HexColor("#111827"),
    spaceBefore=8,
    spaceAfter=7,
)
add_style(
    "KH2",
    "Heading2",
    fontName="Malgun-Bold",
    fontSize=11.2,
    leading=16,
    textColor=colors.HexColor("#374151"),
    spaceBefore=5,
    spaceAfter=4,
)
add_style(
    "KBody",
    "BodyText",
    fontName="Malgun",
    fontSize=8.8,
    leading=13.7,
    alignment=TA_LEFT,
    spaceAfter=5,
)
add_style(
    "KSmall",
    "BodyText",
    fontName="Malgun",
    fontSize=7.7,
    leading=11.5,
    textColor=colors.HexColor("#4b5563"),
    spaceAfter=4,
)
add_style(
    "KCallout",
    "BodyText",
    fontName="Malgun",
    fontSize=8.6,
    leading=13,
    textColor=colors.HexColor("#111827"),
    backColor=colors.HexColor("#f3f4f6"),
    borderColor=colors.HexColor("#d1d5db"),
    borderWidth=0.5,
    borderPadding=7,
    spaceBefore=5,
    spaceAfter=8,
)
add_style(
    "KFormula",
    "BodyText",
    fontName="Malgun",
    fontSize=8.3,
    leading=12.5,
    textColor=colors.HexColor("#111827"),
    backColor=colors.HexColor("#eef2ff"),
    borderColor=colors.HexColor("#c7d2fe"),
    borderWidth=0.4,
    borderPadding=6,
    spaceBefore=4,
    spaceAfter=6,
)


def p(text, style="KBody"):
    return Paragraph(text, styles[style])


def h1(text):
    return p(text, "KH1")


def h2(text):
    return p(text, "KH2")


def bullets(items):
    return ListFlowable(
        [ListItem(Paragraph(item, styles["KBody"]), leftIndent=9) for item in items],
        bulletType="bullet",
        leftIndent=15,
        bulletFontName="Malgun",
        bulletFontSize=7,
        spaceAfter=5,
    )


def numbered(items):
    return ListFlowable(
        [ListItem(Paragraph(item, styles["KBody"]), leftIndent=10) for item in items],
        bulletType="1",
        leftIndent=18,
        bulletFontName="Malgun",
        bulletFontSize=8,
        spaceAfter=5,
    )


def pt(text):
    return Paragraph(text, styles["KSmall"])


def make_table(rows, widths, font_size=7.4):
    data = [[pt(cell) for cell in row] for row in rows]
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Malgun"),
                ("FONT", (0, 0), (-1, 0), "Malgun-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), font_size),
                ("LEADING", (0, 0), (-1, -1), font_size + 3),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d1d5db")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def page_number(canvas, doc):
    canvas.saveState()
    canvas.setFont("Malgun", 8)
    canvas.setFillColor(colors.HexColor("#6b7280"))
    canvas.drawRightString(200 * mm, 10 * mm, f"{doc.page}")
    canvas.restoreState()


story = []

story.append(p("Retrieval-Augmented Generation 논문", "KTitle"))
story.append(p("섹션별 정밀 한국어 해설본", "KTitle"))
story.append(
    p(
        "Patrick Lewis et al., “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks”, arXiv:2005.11401v4, 2021-04-12",
        "KSubtitle",
    )
)
story.append(
    p(
        "요청하신 1:1 번역에 최대한 가까운 학습 경험을 주기 위해 논문 목차와 논리 흐름을 그대로 따라가며 자세히 옮겼습니다. 다만 원문 전체를 대체하는 직역본은 제공하지 않고, 각 문단의 의미를 한국어로 촘촘히 재구성한 정밀 의역·해설본입니다.",
        "KCallout",
    )
)

story.append(h1("읽기 전 핵심 지도"))
story.append(
    p(
        "이 논문의 질문은 단순합니다. 사전학습 언어모델은 많은 사실을 파라미터 안에 기억하지만, 그 지식을 정확히 꺼내 쓰거나 업데이트하거나 근거를 보여 주는 데 약합니다. 그러면 모델 내부 기억과 외부 문서 검색을 결합하면 어떤 일이 생기는가? 저자들은 이 질문에 대한 답으로 RAG를 제안합니다.",
    )
)
story.append(
    p(
        "논문에서 말하는 RAG는 오늘날 실무에서 흔히 쓰는 ‘검색 결과를 프롬프트에 붙여 LLM에 넣는 방식’과 친척 관계지만 완전히 같지는 않습니다. 여기서는 DPR 검색기와 BART 생성기를 확률 모델로 묶고, 검색 문서를 잠재 변수로 보고, fine-tuning 과정에서 검색기 query encoder와 생성기를 함께 학습합니다.",
    )
)
story.append(
    bullets(
        [
            "<b>파라미터형 메모리</b>: BART 같은 생성 모델의 가중치 안에 저장된 지식입니다.",
            "<b>비파라미터형 메모리</b>: Wikipedia 문서 조각을 벡터화해 만든 외부 검색 인덱스입니다.",
            "<b>잠재 문서</b>: 모델이 어떤 문서를 근거로 삼았는지 정답 라벨로 주어지지 않으므로, 검색 문서를 보이지 않는 변수처럼 다룹니다.",
            "<b>marginalization</b>: 여러 후보 문서 각각에 대한 생성 확률을 문서 확률로 가중해 합치는 절차입니다.",
        ]
    )
)

story.append(h1("초록"))
story.append(
    p(
        "초록의 첫 부분은 대형 사전학습 언어모델의 장점과 약점을 동시에 짚습니다. 이런 모델은 파라미터 안에 사실 지식을 저장하고, downstream NLP task에 fine-tuning하면 매우 높은 성능을 낼 수 있습니다. 그러나 지식집약 작업에서는 원하는 지식을 정밀하게 접근하고 조작하는 능력이 충분하지 않기 때문에, 특정 작업을 위해 설계된 구조보다 뒤처질 수 있습니다. 또한 모델 결정의 출처를 제시하는 문제와 세계 지식 갱신 문제도 열려 있습니다.",
    )
)
story.append(
    p(
        "저자들은 외부 비파라미터 메모리에 미분 가능한 방식으로 접근하는 사전학습 모델이 이런 약점을 보완할 수 있다고 봅니다. 이전 연구는 주로 추출형 작업에 집중했지만, 이 논문은 언어 생성을 위한 범용 fine-tuning 방법으로 retrieval-augmented generation, 즉 RAG를 제시합니다.",
    )
)
story.append(
    p(
        "RAG의 파라미터형 메모리는 사전학습 seq2seq 모델이고, 비파라미터형 메모리는 사전학습 신경 검색기가 접근하는 Wikipedia dense vector index입니다. 저자들은 두 가지 형태를 비교합니다. 하나는 생성되는 전체 시퀀스가 같은 검색 passage에 조건화되는 RAG-Sequence이고, 다른 하나는 토큰마다 서로 다른 passage를 쓸 수 있는 RAG-Token입니다.",
    )
)
story.append(
    p(
        "실험적으로는 여러 지식집약 NLP 작업에서 fine-tuning과 평가를 수행합니다. 세 개의 오픈도메인 QA 작업에서 당시 최고 성능을 달성하고, 순수 파라미터형 seq2seq 모델과 작업 특화 retrieve-and-extract 구조를 능가합니다. 생성 작업에서는 RAG가 BART 단독 기준선보다 더 구체적이고 다양하며 사실적인 문장을 생성한다고 보고합니다.",
    )
)

story.append(PageBreak())
story.append(h1("1. 서론"))
story.append(
    p(
        "서론은 사전학습 신경 언어모델이 데이터로부터 깊은 지식을 학습한다는 관찰에서 출발합니다. 외부 메모리 없이도 암묵적 지식 베이스처럼 작동할 수 있다는 점은 흥미롭지만, 이 방식에는 세 가지 문제가 있습니다. 첫째, 기억을 쉽게 확장하거나 고치기 어렵습니다. 둘째, 예측이 어떤 근거에서 나왔는지 파악하기 어렵습니다. 셋째, 환각처럼 사실과 다른 내용을 그럴듯하게 생성할 수 있습니다.",
    )
)
story.append(
    p(
        "파라미터형 메모리와 검색 기반 비파라미터형 메모리를 결합한 하이브리드 모델은 이런 문제를 줄일 수 있습니다. 외부 지식은 직접 수정·확장할 수 있고, 모델이 접근한 지식을 사람이 검사할 수 있기 때문입니다. REALM과 ORQA는 masked language model과 differentiable retriever를 결합해 가능성을 보였지만, 탐구 범위는 오픈도메인 추출형 QA에 제한되어 있었습니다.",
    )
)
story.append(
    p(
        "이 논문은 그런 하이브리드 메모리 아이디어를 NLP의 핵심 작업horse인 seq2seq 모델로 확장합니다. RAG에서는 사전학습 seq2seq transformer가 파라미터형 메모리로, Wikipedia dense vector index가 비파라미터형 메모리로 쓰입니다. 검색기는 입력에 조건화된 잠재 문서를 제공하고, BART 생성기는 입력과 잠재 문서를 함께 보고 출력을 생성합니다.",
    )
)
story.append(
    p(
        "검색 문서는 최종 예측에서 잠재 변수로 취급됩니다. 저자들은 top-K 근사로 문서들을 marginalize합니다. RAG-Sequence는 하나의 문서가 전체 출력 토큰을 책임진다고 가정하고, RAG-Token은 토큰마다 다른 문서가 책임질 수 있다고 봅니다. 이 구조는 T5나 BART처럼 임의의 seq2seq 작업에 fine-tuning할 수 있으며, 생성기와 검색기를 함께 학습할 수 있습니다.",
    )
)
story.append(
    p(
        "저자들이 강조하는 차별점은 두 메모리 구성요소가 모두 사전학습되어 있고 이미 풍부한 지식을 담고 있다는 점입니다. 기존의 많은 메모리 기반 구조는 특정 작업을 위해 처음부터 학습되었지만, RAG는 이미 학습된 검색 접근 능력과 이미 학습된 생성 능력을 결합합니다.",
    )
)
story.append(
    p(
        "결과적으로 RAG는 Natural Questions, WebQuestions, CuratedTrec에서 당시 최고 성능을 얻고, TriviaQA에서도 특수한 salient span masking 사전학습을 쓴 접근보다 강한 결과를 보입니다. MS-MARCO와 Jeopardy 질문 생성에서는 BART보다 사실적이고 구체적이며 다양한 출력을 만들고, FEVER 사실 검증에서도 강한 retrieval supervision을 쓰는 복잡한 pipeline 모델과 근접한 결과를 냅니다. 마지막으로 외부 인덱스를 교체해 모델의 세계 지식을 갱신할 수 있음을 보입니다.",
    )
)

story.append(h1("2. 방법"))
story.append(
    p(
        "방법 절의 핵심은 ‘입력 x로 문서 z를 검색하고, x와 z를 함께 조건으로 출력 y를 생성한다’는 구조를 하나의 확률 모델로 쓰는 것입니다. 검색기는 입력에 대해 passage 분포를 반환하고, 생성기는 원래 입력, 이전 출력 토큰, 검색된 passage를 함께 보고 현재 토큰을 생성합니다.",
    )
)
story.append(
    p(
        "정답 문서가 따로 주어지지 않기 때문에 검색 문서 z는 잠재 변수입니다. 저자들은 이 잠재 문서를 어떤 방식으로 합산할지에 따라 두 모델을 제안합니다. RAG-Sequence는 전체 출력 하나가 같은 문서에 의존한다고 보고, RAG-Token은 각 출력 토큰이 다른 문서에 의존할 수 있다고 봅니다.",
    )
)

story.append(h2("2.1 모델: RAG-Sequence"))
story.append(
    p(
        "RAG-Sequence는 하나의 검색 문서가 전체 타깃 시퀀스 생성을 담당한다고 보는 모델입니다. 검색기가 top-K 문서를 가져오면, 각 문서 z에 대해 생성기가 전체 출력 y의 확률을 계산합니다. 그 뒤 문서가 선택될 확률과 해당 문서 조건에서의 생성 확률을 곱하고, 후보 문서 전체에 대해 합산합니다.",
    )
)
story.append(
    p(
        "p(y|x) ≈ Σ<sub>z∈topK</sub> p<sub>η</sub>(z|x) · Π<sub>i</sub> p<sub>θ</sub>(y<sub>i</sub>|x,z,y<sub>&lt;i</sub>)",
        "KFormula",
    )
)
story.append(
    p(
        "직관적으로는 ‘이 질문에 관련 있어 보이는 문서 K개를 가져오고, 각 문서가 전체 답변을 얼마나 잘 설명하는지 계산한 다음, 검색기가 그 문서를 얼마나 믿는지로 가중한다’는 뜻입니다.",
    )
)

story.append(h2("2.1 모델: RAG-Token"))
story.append(
    p(
        "RAG-Token은 토큰마다 다른 문서를 사용할 수 있게 합니다. 각 출력 위치 i에서 검색된 top-K 문서 각각에 대해 다음 토큰 확률을 계산하고, 그 토큰 단계에서 문서 확률로 가중합합니다. 그런 토큰별 확률을 전체 시퀀스 길이만큼 곱합니다.",
    )
)
story.append(
    p(
        "p(y|x) ≈ Π<sub>i</sub> Σ<sub>z∈topK</sub> p<sub>η</sub>(z|x) · p<sub>θ</sub>(y<sub>i</sub>|x,z,y<sub>&lt;i</sub>)",
        "KFormula",
    )
)
story.append(
    p(
        "이 모델은 하나의 답변 안에서 여러 문서의 정보를 섞어야 하는 경우에 더 유연합니다. 예를 들어 Jeopardy 질문 생성처럼 한 문장에 두 개 이상의 사실 단서가 들어가야 하는 작업에서 유리할 수 있습니다. 반대로 sequence classification처럼 출력이 길이 1의 class label이면 두 모델은 사실상 같아집니다.",
    )
)

story.append(h2("2.2 검색기: DPR"))
story.append(
    p(
        "검색 구성요소는 Dense Passage Retriever(DPR)를 기반으로 합니다. DPR은 bi-encoder 구조입니다. 문서 encoder는 문서의 dense representation을 만들고, query encoder는 질문의 dense representation을 만듭니다. 두 벡터의 내적이 클수록 문서가 query와 관련 있다고 봅니다.",
    )
)
story.append(
    p(
        "가장 높은 prior probability를 가진 문서 목록을 찾는 문제는 Maximum Inner Product Search(MIPS) 문제입니다. 논문은 이 문제를 sub-linear time으로 근사적으로 풀 수 있다고 설명합니다. 저자들은 DPR의 사전학습 bi-encoder로 검색기를 초기화하고 문서 인덱스를 구축합니다. 이 문서 인덱스가 RAG의 비파라미터형 메모리입니다.",
    )
)

story.append(h2("2.3 생성기: BART"))
story.append(
    p(
        "생성기는 어떤 encoder-decoder 모델도 될 수 있지만, 논문은 BART-large를 사용합니다. BART-large는 약 4억 개 파라미터를 가진 사전학습 seq2seq transformer입니다. 입력과 검색된 문서를 결합하는 방식은 단순합니다. 원래 입력과 검색 내용을 이어 붙여 BART에 넣습니다.",
    )
)
story.append(
    p(
        "BART는 denoising objective와 여러 noising function으로 사전학습되었고 다양한 생성 작업에서 강한 성능을 보였습니다. 논문은 이후 BART generator의 파라미터를 RAG의 파라미터형 메모리라고 부릅니다.",
    )
)

story.append(h2("2.4 학습"))
story.append(
    p(
        "학습에서는 어떤 문서를 검색해야 하는지에 대한 직접 supervision 없이 검색기와 생성기를 함께 학습합니다. fine-tuning 데이터는 입력/출력 쌍으로 구성됩니다. 목적함수는 정답 타깃의 negative marginal log-likelihood를 최소화하는 것입니다. 즉 정답 출력이 나오도록 문서 후보들에 대한 확률을 합산한 값을 높입니다.",
    )
)
story.append(
    p(
        "문서 encoder를 학습 중 업데이트하면 문서 인덱스도 주기적으로 다시 만들어야 해서 비용이 큽니다. 저자들은 강한 성능을 위해 그 단계가 필요하지 않다고 보고, 문서 encoder와 인덱스는 고정합니다. 대신 query encoder와 BART generator만 fine-tuning합니다.",
    )
)

story.append(h2("2.5 디코딩"))
story.append(
    p(
        "테스트 시점에서 RAG-Sequence와 RAG-Token은 서로 다른 디코딩 근사가 필요합니다. RAG-Token은 표준 autoregressive seq2seq generator처럼 볼 수 있으므로 일반 beam decoder에 넣을 수 있습니다.",
    )
)
story.append(
    p(
        "RAG-Sequence는 likelihood가 일반적인 토큰별 likelihood로 깔끔하게 분해되지 않습니다. 그래서 문서마다 beam search를 실행하고, 각 hypothesis를 문서 조건에서 점수화합니다. 후보가 어떤 문서 beam에는 없을 수 있기 때문에, 정확히 계산하려면 추가 forward pass로 빠진 후보의 확률을 추정해야 합니다. 저자들은 이것을 Thorough Decoding이라고 부릅니다.",
    )
)
story.append(
    p(
        "긴 출력에서는 후보 집합이 커져 추가 forward pass 비용이 커집니다. 그래서 더 빠른 근사도 제안합니다. 특정 문서 beam에서 생성되지 않은 후보의 확률을 0처럼 취급해 추가 계산을 생략하는 방식이며, 이를 Fast Decoding이라고 부릅니다.",
    )
)

story.append(PageBreak())
story.append(h1("3. 실험"))
story.append(
    p(
        "실험은 다양한 지식집약 작업에서 RAG를 평가합니다. 모든 실험에서 비파라미터형 지식 원천으로 하나의 Wikipedia dump를 사용합니다. Lee et al.과 Karpukhin et al.을 따라 2018년 12월 dump를 사용하고, 각 article을 서로 겹치지 않는 100단어 chunk로 나누어 총 2,100만 개 문서를 만듭니다.",
    )
)
story.append(
    p(
        "문서 encoder로 각 chunk의 embedding을 계산하고, FAISS를 사용해 MIPS index를 구축합니다. 빠른 검색을 위해 Hierarchical Navigable Small World 근사를 사용합니다. 학습 중에는 query마다 top 문서를 검색하며, 학습과 테스트에서 사용할 문서 수는 dev data로 조정합니다.",
    )
)

story.append(h2("3.1 오픈도메인 질문응답"))
story.append(
    p(
        "오픈도메인 QA는 지식집약 작업의 대표적인 실제 응용이자 평가장입니다. RAG는 질문과 답변을 input-output text pair로 보고 답변의 negative log-likelihood를 직접 최소화합니다. 비교 대상은 크게 두 부류입니다. 하나는 검색된 문서에서 answer span을 뽑는 추출형 QA paradigm이고, 다른 하나는 검색 없이 파라미터형 지식만으로 답을 생성하는 closed-book QA입니다.",
    )
)
story.append(
    p(
        "데이터셋은 Natural Questions, TriviaQA, WebQuestions, CuratedTrec 네 가지입니다. CuratedTrec과 WebQuestions는 작기 때문에 DPR을 따라 Natural Questions로 학습한 RAG 모델로 초기화합니다. 평가는 기존 연구와 같은 train/dev/test split을 쓰고 Exact Match(EM)를 보고합니다.",
    )
)

story.append(h2("3.2 추상적 질문응답"))
story.append(
    p(
        "RAG는 단순히 문서에서 답 span을 뽑는 것을 넘어 자유 형식의 abstractive answer를 생성할 수 있습니다. 이를 보기 위해 MS-MARCO NLG task v2.1을 사용합니다. 이 작업에는 질문, 검색엔진이 가져온 gold passage 10개, passage를 바탕으로 사람이 작성한 완전한 문장 답변이 들어 있습니다.",
    )
)
story.append(
    p(
        "하지만 저자들은 supplied passage를 쓰지 않고 질문과 답변만 사용합니다. 이렇게 해야 MS-MARCO를 open-domain abstractive QA처럼 다룰 수 있기 때문입니다. 단, 일부 질문은 gold passage 없이는 reference answer와 맞추기 어렵고, 어떤 질문은 Wikipedia만으로 답하기 어렵습니다. 이런 경우 RAG는 파라미터형 지식에 기대어 그럴듯한 답을 생성할 수 있습니다.",
    )
)

story.append(h2("3.3 Jeopardy 질문 생성"))
story.append(
    p(
        "생성 능력을 QA가 아닌 환경에서 평가하기 위해 Jeopardy 질문 생성을 사용합니다. 일반 QA 데이터셋의 질문은 짧고 단순한 경우가 많으므로, 더 어려운 생성 작업으로 답 entity가 주어졌을 때 그 entity를 맞히게 하는 사실 기반 문장을 생성하게 합니다.",
    )
)
story.append(
    p(
        "Jeopardy 형식에서는 하나의 entity를 추측하게 하는 정밀한 사실 진술이 필요합니다. 예를 들어 정답이 ‘The World Cup’이면, 멕시코가 1986년에 두 번 개최한 첫 나라가 되었다는 식의 단서를 포함한 문장이 질문 역할을 합니다. 이런 생성은 지식집약적이고 사실성이 중요합니다.",
    )
)
story.append(
    p(
        "SearchQA split을 사용하며, 약 10만 개 train, 1.4만 개 dev, 2.7만 개 test 예시가 있습니다. 비교를 위해 BART 모델도 학습합니다. 자동 평가는 entity matching에 더 높은 가중치를 주는 Q-BLEU-1을 사용하고, 사실성과 구체성을 평가하기 위한 사람 평가도 수행합니다.",
    )
)

story.append(h2("3.4 사실 검증"))
story.append(
    p(
        "FEVER는 자연어 claim이 Wikipedia에 의해 지지되는지, 반박되는지, 정보가 부족한지를 분류하는 작업입니다. 이 작업은 claim 관련 evidence를 Wikipedia에서 찾고, 그 evidence를 바탕으로 entailment reasoning을 수행해야 합니다. 따라서 검색과 추론이 결합된 까다로운 작업입니다.",
    )
)
story.append(
    p(
        "저자들은 FEVER label을 각각 하나의 출력 토큰으로 매핑하고, claim-class pair만으로 직접 학습합니다. 중요한 차이는 대부분의 FEVER 접근과 달리 검색된 evidence에 대한 supervision을 쓰지 않는다는 점입니다. 실제 환경에서는 retrieval supervision이 없는 경우가 많기 때문에, 이런 설정의 모델은 적용 범위가 넓습니다.",
    )
)

story.append(h1("4. 결과"))
story.append(h2("4.1 오픈도메인 QA 결과"))
story.append(
    make_table(
        [
            ["모델", "NQ", "TQA", "WQ", "CT"],
            ["T5-11B closed-book", "34.5", "- / 50.1", "37.4", "-"],
            ["T5-11B+SSM", "36.6", "- / 60.5", "44.7", "-"],
            ["REALM", "40.4", "- / -", "40.7", "46.8"],
            ["DPR", "41.5", "57.9 / -", "41.1", "50.6"],
            ["RAG-Token", "44.1", "55.2 / 66.1", "45.5", "50.0"],
            ["RAG-Sequence", "44.5", "56.8 / 68.0", "45.2", "52.2"],
        ],
        [54 * mm, 28 * mm, 34 * mm, 28 * mm, 28 * mm],
    )
)
story.append(Spacer(1, 5))
story.append(
    p(
        "RAG는 네 개 오픈도메인 QA 작업 모두에서 강한 결과를 보입니다. 논문은 RAG가 closed-book 방식의 생성 유연성과 open-book 방식의 검색 성능을 결합한다고 해석합니다. REALM이나 T5+SSM처럼 비싼 특수 사전학습 objective 없이도 좋은 결과를 얻는다는 점도 강조합니다.",
    )
)
story.append(
    p(
        "RAG의 검색기는 Natural Questions와 TriviaQA에 대한 retrieval supervision으로 학습된 DPR 검색기로 초기화됩니다. 그럼에도 DPR QA 시스템이 사용하는 cross-encoder reranker와 extractive reader 없이도 경쟁력 있는 성능을 보입니다. 생성 방식의 장점은 정답 문자열이 문서에 그대로 들어 있지 않더라도 단서를 가진 문서가 정답 생성에 기여할 수 있다는 것입니다. Natural Questions에서는 검색된 문서에 정답이 없는 경우에도 11.8% 정확도를 보였다고 보고합니다.",
    )
)

story.append(h2("4.2 추상적 QA 결과"))
story.append(
    p(
        "Open MS-MARCO NLG에서 RAG-Sequence는 BART보다 BLEU와 ROUGE-L 모두 2.6점 높습니다. 이 결과는 꽤 인상적인데, 기존 최고 모델들은 reference answer를 만들기 위해 필요한 gold passage를 볼 수 있었지만 RAG는 그것을 보지 않았기 때문입니다. 또한 일부 질문은 gold passage가 없으면 답하기 어렵고, 모든 질문이 Wikipedia만으로 답해지는 것도 아닙니다.",
    )
)
story.append(
    p(
        "정성적으로 저자들은 RAG가 BART보다 hallucination이 적고 사실적으로 맞는 텍스트를 더 자주 만든다고 봅니다. 이후 diversity 분석에서도 RAG generation이 BART generation보다 더 다양하다고 설명합니다.",
    )
)

story.append(h2("4.3 Jeopardy 질문 생성 결과"))
story.append(
    p(
        "Jeopardy 질문 생성에서는 RAG-Token이 RAG-Sequence보다 낫고, 두 RAG 모델 모두 Q-BLEU-1에서 BART를 능가합니다. 452개 BART/RAG-Token generation pair를 두고 사람 평가도 수행했습니다.",
    )
)
story.append(
    make_table(
        [
            ["평가 항목", "BART 우세", "RAG 우세", "둘 다 좋음", "둘 다 나쁨", "다수결 없음"],
            ["사실성", "7.1%", "42.7%", "11.7%", "17.7%", "20.8%"],
            ["구체성", "16.8%", "37.4%", "11.8%", "6.9%", "20.1%"],
        ],
        [36 * mm, 29 * mm, 29 * mm, 33 * mm, 33 * mm, 33 * mm],
    )
)
story.append(Spacer(1, 5))
story.append(
    p(
        "평가자들은 BART가 더 사실적이라고 본 경우보다 RAG가 더 사실적이라고 본 경우를 훨씬 많이 선택했습니다. 구체성에서도 RAG가 큰 차이로 앞섭니다. 저자들은 Jeopardy 질문이 둘 이상의 사실 조각을 포함하는 경우가 많으므로, 토큰마다 다른 문서를 사용할 수 있는 RAG-Token이 특히 맞는 구조일 수 있다고 해석합니다.",
    )
)
story.append(
    p(
        "Hemingway 예시에서는 RAG-Token이 ‘A Farewell to Arms’를 생성할 때 한 문서의 posterior를 높게 두고, ‘The Sun Also Rises’를 생성할 때 다른 문서의 posterior를 높게 둡니다. 흥미로운 점은 제목의 첫 토큰이 생성된 뒤 posterior가 평평해진다는 것입니다. 이는 외부 문서가 생성을 유도하고, 나머지는 BART의 파라미터형 기억이 완성할 수 있음을 시사합니다.",
    )
)

story.append(h2("4.4 사실 검증 결과"))
story.append(
    p(
        "FEVER 3-way classification에서 RAG는 복잡한 pipeline 시스템인 당시 최고 모델과 4.3% 이내 차이를 보입니다. 그 pipeline 모델들은 도메인 특화 구조, 상당한 engineering, 중간 retrieval supervision을 사용하지만 RAG는 그런 evidence supervision이 없습니다.",
    )
)
story.append(
    p(
        "2-way classification에서도 RAG는 gold evidence sentence를 받은 RoBERTa 모델과 2.7% 이내 차이입니다. RAG가 검색한 문서가 FEVER gold evidence와 얼마나 겹치는지도 분석합니다. top retrieved document의 article title이 gold article과 일치하는 경우가 71%, top 10 안에 gold article이 있는 경우가 90%입니다.",
    )
)

story.append(h2("4.5 추가 결과"))
story.append(
    p(
        "생성 다양성 분석에서는 distinct n-gram 비율을 사용합니다. RAG-Sequence가 RAG-Token보다 더 다양한 generation을 만들고, 두 RAG 모델 모두 별도 diversity-promoting decoding 없이 BART보다 훨씬 다양합니다.",
    )
)
story.append(
    p(
        "retrieval ablation에서는 학습 중 검색기를 freeze하면 모든 작업에서 성능이 떨어집니다. 이는 task에 맞게 검색을 학습하는 것이 RAG의 핵심이라는 뜻입니다. BM25 기반 retriever와도 비교하는데, FEVER에서는 claim이 entity 중심이라 word overlap 기반 BM25가 강하지만, 다른 작업 특히 오픈도메인 QA에서는 differentiable dense retrieval이 중요합니다.",
    )
)
story.append(
    p(
        "index hot-swapping 실험은 RAG의 비파라미터형 메모리를 테스트 시점에 바꿔 지식을 업데이트할 수 있음을 보여 줍니다. 2016년 Wikipedia dump와 2018년 Wikipedia dump로 각각 인덱스를 만들고, 두 시점 사이에 바뀐 세계 지도자 82명에 대해 질문합니다. 맞는 시점의 인덱스를 쓰면 약 70%와 68% 정확도를 얻지만, 시점이 어긋난 인덱스를 쓰면 정확도가 크게 낮아집니다. 이는 모델 재학습 없이 외부 메모리 교체만으로 세계 지식을 바꿀 수 있음을 보여 줍니다.",
    )
)
story.append(
    p(
        "검색 문서 수의 효과도 봅니다. 학습은 5개 또는 10개 latent document로 했지만 큰 차이는 없었습니다. 테스트 시 문서 수를 늘리면 RAG-Sequence의 오픈도메인 QA 성능은 단조롭게 좋아지고, RAG-Token은 10개 근처에서 peak를 보입니다. MS-MARCO에서는 문서 수 증가가 RAG-Token의 ROUGE-L을 높이는 대신 BLEU-1을 낮추는 경향이 있습니다.",
    )
)

story.append(PageBreak())
story.append(h1("5. 관련 연구"))
story.append(
    p(
        "관련 연구 절은 RAG가 여러 흐름을 하나로 묶는 위치에 있음을 설명합니다. 단일 작업 검색 연구에서는 오픈도메인 QA, fact checking, fact completion, long-form QA, Wikipedia article generation, dialogue, translation, language modeling 등에서 retrieval이 성능을 올린다는 결과가 있었습니다. RAG는 이런 개별 성공을 하나의 검색 기반 architecture로 통합할 수 있음을 보여 줍니다.",
    )
)
story.append(
    p(
        "범용 NLP architecture 흐름에서는 retrieval 없이도 사전학습 언어모델이 GLUE 같은 classification task와 생성 작업에서 강한 성능을 보였습니다. GPT-2는 left-to-right language model로 discriminative/generative task 전반의 가능성을 보였고, BART와 T5는 encoder-decoder 사전학습 모델로 더 강한 성능을 냈습니다. RAG는 여기에 retrieval module을 학습해 generative language model을 보강합니다.",
    )
)
story.append(
    p(
        "learned retrieval 연구는 문서 검색 자체를 학습하는 흐름입니다. 어떤 연구는 QA 같은 downstream task를 돕기 위해 검색기를 강화학습, search, latent variable approach 등으로 최적화했습니다. RAG도 latent variable 관점을 사용하지만, 하나의 retrieval-based architecture가 다양한 작업에 fine-tuning될 수 있음을 보인다는 점이 강조됩니다.",
    )
)
story.append(
    p(
        "memory-based architecture 관점에서 RAG의 문서 인덱스는 neural network가 attend할 수 있는 대형 외부 메모리입니다. 중요한 점은 이 메모리가 분산 표현만이 아니라 raw text로 구성된다는 것입니다. 그래서 사람이 읽을 수 있어 해석 가능성에 도움을 주고, 사람이 문서를 고치거나 인덱스를 바꿔 메모리를 업데이트할 수 있습니다.",
    )
)
story.append(
    p(
        "retrieve-and-edit 접근과도 유사점이 있습니다. 그런 방법은 주어진 입력과 비슷한 training input-output pair를 검색하고, 그것을 수정해 최종 출력을 만듭니다. RAG는 관련 training pair를 편집하기보다 여러 evidence document의 내용을 집계하고, latent retrieval을 학습하며, 관련 예시가 아니라 근거 문서를 검색한다는 점에서 다릅니다.",
    )
)

story.append(h1("6. 논의"))
story.append(
    p(
        "논의 절은 논문의 결론입니다. 저자들은 파라미터형 메모리와 비파라미터형 메모리에 모두 접근할 수 있는 하이브리드 생성 모델을 제시했고, RAG가 오픈도메인 QA에서 당시 최고 수준 성능을 얻었다고 정리합니다. 사람 평가에서는 순수 파라미터형 BART보다 RAG generation이 더 사실적이고 구체적이라고 선호되었습니다.",
    )
)
story.append(
    p(
        "학습된 retrieval component를 자세히 분석해 효과를 확인했고, retrieval index hot-swapping으로 재학습 없이 모델 지식을 업데이트할 수 있음을 보였습니다. 미래 연구로는 BART와 유사한 denoising objective나 다른 objective를 사용해 검색기와 생성기를 처음부터 joint pre-training하는 방향을 제안합니다.",
    )
)
story.append(
    p(
        "논문이 여는 연구 방향은 두 가지입니다. 첫째, 파라미터형 메모리와 비파라미터형 메모리가 어떻게 상호작용하는지 이해하는 것입니다. 둘째, 두 종류의 메모리를 다양한 NLP 작업에서 가장 효과적으로 결합하는 방법을 찾는 것입니다.",
    )
)

story.append(h1("Broader Impact"))
story.append(
    p(
        "저자들은 RAG가 이전 방식보다 사회적으로 긍정적인 효과를 줄 수 있다고 봅니다. Wikipedia 같은 실제 factual knowledge에 더 강하게 grounding되므로 환각을 줄이고, 더 사실적인 생성을 만들며, 제어 가능성과 해석 가능성을 높일 수 있기 때문입니다. 의료 인덱스를 붙여 관련 질문에 답하게 하거나, 사람들이 업무를 더 효율적으로 수행하도록 돕는 등 다양한 응용을 기대합니다.",
    )
)
story.append(
    p(
        "동시에 외부 지식 원천이 완전히 사실적이거나 편향이 없을 수는 없습니다. RAG도 언어모델로 사용될 수 있으므로 GPT-2류 모델에서 제기된 우려가 일부 적용됩니다. 예를 들어 악성 콘텐츠, 허위·오도성 뉴스나 소셜미디어 글, 사칭, 스팸·피싱 자동화에 쓰일 수 있습니다. 고급 언어모델이 일부 일자리 자동화에 영향을 줄 가능성도 언급합니다.",
    )
)
story.append(
    p(
        "저자들은 이런 위험을 줄이기 위해 AI 시스템을 오도성 콘텐츠나 자동화된 스팸·피싱에 대응하는 데 사용할 수 있다고 제안합니다.",
    )
)

story.append(h1("부록 요약"))
story.append(h2("A. 구현 세부사항"))
story.append(
    p(
        "오픈도메인 QA test number는 RAG-Token에서 15개 검색 문서, RAG-Sequence에서 50개 검색 문서를 사용해 보고합니다. 답변이 대체로 짧기 때문에 RAG-Sequence에서는 Thorough Decoding을 사용합니다. QA에서는 beam search가 성능을 개선하지 않아 greedy decoding을 사용합니다.",
    )
)
story.append(
    p(
        "Open-MSMarco와 Jeopardy 질문 생성에서는 두 RAG 모델 모두 10개 검색 문서를 사용하고, BART-large baseline도 학습합니다. beam size는 4이며, RAG-Sequence에는 Fast Decoding을 사용합니다. Thorough Decoding은 이 설정에서 성능 향상이 없었습니다.",
    )
)

story.append(h2("B. 사람 평가"))
story.append(
    p(
        "사람 평가에서는 화면 위치 편향을 피하기 위해 어떤 모델이 sentence A/B에 대응되는지 무작위화했습니다. 평가자에게 인터넷으로 주제를 조사하도록 허용하고, 자세한 지침과 예제를 제공합니다. 평가자 품질을 확인하기 위해 gold sentence도 포함했고, 성능이 좋지 않은 두 평가자의 annotation은 제거했습니다.",
    )
)

story.append(h2("C. 학습 설정"))
story.append(
    p(
        "모든 RAG 모델과 BART baseline은 Fairseq로 학습합니다. mixed precision을 사용하고, 32GB NVIDIA V100 GPU 8장에 분산해 학습하지만, 학습과 추론은 한 GPU에서도 실행할 수 있습니다. FAISS MIPS는 CPU에서도 충분히 빠르다고 보고, Wikipedia 전체 문서 인덱스 벡터를 CPU 메모리에 저장합니다.",
    )
)
story.append(
    p(
        "논문 제출 이후 코드는 HuggingFace Transformers로 port되었고, 더 깔끔하고 사용하기 쉬우며 이전 버전과 동등한 성능을 낸다고 설명합니다. FAISS compression 도구를 사용해 CPU 메모리 요구량을 36GB까지 줄였다고도 덧붙입니다.",
    )
)

story.append(h2("D. 오픈도메인 QA 추가 세부사항"))
story.append(
    p(
        "오픈도메인 QA에서는 한 질문에 여러 answer annotation이 있는 경우가 많습니다. 추출형 모델은 training data 준비에서 여러 annotation을 활용해 문서 안 matching span을 찾습니다. RAG도 Natural Questions와 WebQuestions에서 여러 annotation을 각각 별도 pair로 학습해 약간의 정확도 향상을 얻습니다.",
    )
)
story.append(
    p(
        "TriviaQA에는 유효 답변 후보가 많지만 일부는 emoji나 spelling variant처럼 training target으로 부적합합니다. 그래서 top 1000 문서 안에 등장하지 않는 답변 후보는 제거합니다. CuratedTrec은 답이 정규표현식 형태이므로, top 1000 문서에서 regex와 가장 자주 match되는 답을 supervision target으로 사용합니다.",
    )
)

story.append(h2("E. FEVER 추가 세부사항"))
story.append(
    p(
        "FEVER classification에서는 BART 관행을 따라 claim을 먼저 재생성하고, 마지막 hidden state representation으로 분류한 뒤 문서 전체에 대해 marginalization해 class probability를 얻습니다. FEVER에는 claim classification과 evidence sentence extraction이라는 두 sub-task가 있지만, 논문은 classification을 다룹니다. 사용한 Wikipedia dump가 FEVER와 달라 evidence extraction을 직접 다루기는 쉽지 않다고 설명합니다.",
    )
)

story.append(h2("F. Null Document 확률"))
story.append(
    p(
        "저자들은 유용한 문서가 검색되지 않는 경우를 모델링하기 위해 REALM과 비슷한 Null document mechanism도 실험했습니다. 빈 문서를 추가로 retrieve하고, 그 null document에 대한 logit을 예측한 뒤 marginalization하는 방식입니다. null document logit은 null embedding, static learned bias, neural network 등으로 모델링했지만 성능 개선이 없어 단순성을 위해 제외합니다.",
    )
)

story.append(h2("G. 파라미터 수"))
story.append(
    p(
        "RAG에는 DPR의 BERT-base query encoder와 document encoder가 각각 1.1억 파라미터를 갖습니다. 다만 document encoder는 직접 학습하지 않습니다. BART-large generator는 4.06억 trainable parameter를 갖고, 전체 trainable parameter는 약 6.26억입니다. 비교 대상으로 언급되는 T5-11B는 110억 trainable parameter를 갖습니다.",
    )
)
story.append(
    p(
        "RAG-Sequence는 Natural Questions에서 44.5 EM을 달성하는데, 비슷한 크기의 T5-large(7.7억 parameter)는 28.9 EM에 그칩니다. 저자들은 하이브리드 parametric/non-parametric model이 강한 오픈도메인 QA 성능을 위해 훨씬 적은 trainable parameter를 요구한다고 해석합니다.",
    )
)

story.append(h2("H. Retrieval Collapse"))
story.append(
    p(
        "초기 실험에서는 story generation 같은 일부 작업에서 retrieval component가 collapse되어 입력과 무관하게 같은 문서만 검색하는 현상을 관찰했습니다. 이런 경우 생성기는 문서를 무시하게 되고 RAG는 BART와 비슷하게 작동합니다. 원인은 해당 작업이 명시적 사실 지식을 덜 요구하거나, 타깃 시퀀스가 길어 검색기에 가는 gradient가 덜 informative하기 때문일 수 있습니다.",
    )
)

story.append(h2("I. 데이터셋 규모"))
story.append(
    make_table(
        [
            ["작업", "Train", "Development", "Test"],
            ["Natural Questions", "79,169", "8,758", "3,611"],
            ["TriviaQA", "78,786", "8,838", "11,314"],
            ["WebQuestions", "3,418", "362", "2,033"],
            ["CuratedTrec", "635", "134", "635"],
            ["Jeopardy Question Generation", "97,392", "13,714", "26,849"],
            ["MS-MARCO", "153,726", "12,468", "101,093"],
            ["FEVER-3-way", "145,450", "10,000", "10,000"],
            ["FEVER-2-way", "96,966", "6,666", "6,666"],
        ],
        [76 * mm, 34 * mm, 42 * mm, 34 * mm],
    )
)

story.append(h1("정리: 이 논문을 이해했다는 기준"))
story.append(
    numbered(
        [
            "RAG는 생성 모델의 파라미터형 지식과 Wikipedia index 같은 비파라미터형 지식을 결합한다.",
            "검색 문서는 정답 supervision이 아니라 latent variable로 취급되고, top-K 문서에 대해 marginalization한다.",
            "RAG-Sequence는 전체 출력이 같은 문서에 의존한다고 보고, RAG-Token은 토큰마다 다른 문서를 사용할 수 있다.",
            "검색기는 DPR, 생성기는 BART-large이며, document encoder와 index는 고정하고 query encoder와 generator를 fine-tuning한다.",
            "RAG는 오픈도메인 QA뿐 아니라 abstractive QA, Jeopardy 질문 생성, FEVER classification에서도 유용함을 보인다.",
            "외부 인덱스 hot-swapping으로 세계 지식을 갱신할 수 있다는 점이 순수 파라미터형 모델과의 큰 차이다.",
            "그러나 검색 품질, evidence 충실성, 계산 비용, 외부 지식의 편향 같은 한계는 남아 있다.",
        ]
    )
)

story.append(h1("출처"))
story.append(
    p(
        "원문: Patrick Lewis et al., “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks”, arXiv:2005.11401v4. https://arxiv.org/pdf/2005.11401",
        "KSmall",
    )
)
story.append(
    p(
        "arXiv HTML version and metadata were used to verify section order, revision date, and table values.",
        "KSmall",
    )
)


doc = SimpleDocTemplate(
    OUTPUT,
    pagesize=A4,
    rightMargin=17 * mm,
    leftMargin=17 * mm,
    topMargin=16 * mm,
    bottomMargin=15 * mm,
)
doc.build(story, onFirstPage=page_number, onLaterPages=page_number)
print(OUTPUT)
