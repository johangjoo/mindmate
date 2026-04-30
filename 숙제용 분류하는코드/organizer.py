import os
import json
import logging
import sys
import asyncio
from datetime import datetime
from typing import List, Dict, Any

from openai import OpenAI
from dotenv import load_dotenv

# 프로젝트 내부 임포트
# tools 디렉토리에서 실행될 때 상위 디렉토리를 path에 추가하여 src 임포트 가능하게 함
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.config import load_config
from src.memory_server_client import MemoryServerClient

# 윈도우 한글 출력 인코딩 설정
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.detach(), encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.detach(), encoding='utf-8')

# 환경 변수 로드
load_dotenv()

# 로깅 설정
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class MindMateOrganizer:
    def __init__(self):
        # 설정 로드
        try:
            self.config = load_config()
        except RuntimeError as e:
            logging.error(f"설정 로드 실패: {e}")
            sys.exit(1)

        if not self.config.api_key:
            raise ValueError("OPENAI_API_KEY가 필요합니다.")
        
        self.openai_client = OpenAI(api_key=self.config.api_key)
        
        # 메모리 서버 클라이언트 초기화
        self.client = MemoryServerClient(
            base_url=self.config.memory_server_url,
            user_id=self.config.memory_user_id,
            api_key=self.config.memory_api_key
        )
        
        self.today = datetime.now().strftime("%Y-%m-%d")

    async def fetch_interactions(self) -> List[Dict[str, Any]]:
        logging.info(f"사용자 '{self.client.user_id}'의 대화 내역 조회 중...")
        try:
            # 최근 50건의 대화 내역 조회
            interactions = await self.client.get_interactions(limit=50)
            if not interactions:
                logging.info("데이터 발견되지 않음.")
                return []
            logging.info(f"총 {len(interactions)}개의 데이터 발견.")
            return interactions
        except Exception as e:
            logging.error(f"대화 내역 조회 중 오류 발생: {e}")
            return []

    def analyze_data(self, interactions: List[Dict[str, Any]]) -> Dict[str, Any]:
        logging.info("OpenAI AI 분석 진행 중...")
        
        # 대화 내역 포맷팅 (시간순 정렬을 위해 뒤집음)
        formatted_interactions = "\n".join([
            f"날짜: {i.get('interaction_date')}\n내용: {i.get('conversation_text')}\n---"
            for i in reversed(interactions[:20]) # 최근 20일치 대화 분석
        ])

        prompt = f"""
        당신은 데이터 정리 전문가입니다. 다음 대화 내역을 분석하여 JSON으로 분류하세요.
        오늘 날짜: {self.today}

        분류 기준:
        1. 'diaries': {self.today} 이전의 대화 내용 중 일기로 기록할 만한 중요한 개인적 경험이나 감정 (날짜, 내용, 감정 포함)
        2. 'tasks': 향후 수행해야 할 구체적인 할 일 (제목, 마감일, 우선순위 포함)

        데이터:
        {formatted_interactions}

        응답은 반드시 마크다운 없이 순수 JSON 형태여야 합니다:
        {{
            "diaries": [
                {{ "날짜": "YYYY-MM-DD", "내용": "...", "감정": "..." }}
            ],
            "tasks": [
                {{ "제목": "...", "마감일": "YYYY-MM-DD", "우선순위": "높음/중간/낮음" }}
            ]
        }}
        """

        try:
            response = self.openai_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "당신은 데이터 정리 전문가입니다."},
                    {"role": "user", "content": prompt}
                ],
                response_format={ "type": "json_object" }
            )
            content = response.choices[0].message.content
            return json.loads(content)
        except Exception as e:
            logging.error(f"AI 분석 중 오류 발생: {e}")
            return {"diaries": [], "tasks": []}

    async def save_to_server(self, analyzed_data: Dict[str, Any]):
        logging.info("분석 결과를 서버에 저장 중...")
        
        diaries = analyzed_data.get("diaries", [])
        for diary in diaries:
            diary_date = diary.get("날짜")
            content = diary.get("내용")
            emotion = diary.get("감정")
            
            if diary_date and content:
                diary_text = f"내용: {content}\n감정: {emotion}"
                try:
                    await self.client.create_diary(diary_text=diary_text, diary_date=diary_date)
                    logging.info(f"일기 저장 완료: {diary_date}")
                except Exception as e:
                    logging.error(f"일기 저장 실패 ({diary_date}): {e}")

        tasks = analyzed_data.get("tasks", [])
        for task in tasks:
            title = task.get("제목")
            due_date = task.get("마감일")
            priority = task.get("우선순위")
            
            if title:
                task_text = f"할 일: {title}\n우선순위: {priority}"
                # 마감일이 유효하지 않으면 오늘 날짜 사용
                target_date = due_date if due_date else self.today
                try:
                    await self.client.create_task(task_text=task_text, task_date=target_date)
                    logging.info(f"할 일 저장 완료: {target_date} - {title}")
                except Exception as e:
                    logging.error(f"할 일 저장 실패 ({target_date}): {e}")

    async def run(self):
        # 1. 데이터 조회
        interactions = await self.fetch_interactions()
        if not interactions:
            logging.warning("분석할 대화 내역이 없습니다.")
            return
        
        # 2. AI 분석
        result = self.analyze_data(interactions)
        
        # 3. 서버 저장
        await self.save_to_server(result)
        
        print("\n[정리 완료]")
        print(f"일기: {len(result.get('diaries', []))}건, 할 일: {len(result.get('tasks', []))}건이 서버에 저장되었습니다.")

if __name__ == "__main__":
    asyncio.run(MindMateOrganizer().run())
