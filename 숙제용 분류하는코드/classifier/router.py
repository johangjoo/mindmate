from fastapi import APIRouter, HTTPException, Query
from typing import List, Optional
from .service import ClassifierService
from .models import ClassificationResponse

router = APIRouter(
    prefix="/classifier",
    tags=["classifier"]
)

service = ClassifierService()

@router.post("/process", response_model=ClassificationResponse)
async def process_interactions(
    user_name: Optional[str] = Query(None, description="분류할 사용자의 이름"),
    limit: int = Query(50, description="가져올 interaction 개수"),
    save: bool = Query(False, description="결과를 DB(diaries, tasks)에 저장할지 여부")
):
    """
    MongoDB의 interactions 컬렉션에서 데이터를 가져와 일기와 할 일로 분류합니다.
    """
    try:
        # 1. Interactions 가져오기
        interactions = await service.fetch_interactions(user_name=user_name, limit=limit)
        
        if not interactions:
            return ClassificationResponse(diaries=[], tasks=[])
            
        # 2. AI를 통한 분류
        result = await service.classify_interactions(interactions)
        
        # 3. 필요한 경우 결과 저장
        if save:
            await service.save_results(result)
            
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/interactions")
async def list_interactions(user_name: Optional[str] = None, limit: int = 50):
    """
    현재 저장된 interactions 목록을 조회합니다 (디버깅용).
    """
    return await service.fetch_interactions(user_name=user_name, limit=limit)
