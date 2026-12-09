from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.db.deps import get_db
from app.schemas.loyalty import (
    BeneficiaryResponse,
    ChallengeResponse,
    CreateBeneficiaryRequest,
    CreateChallengeRequest,
    LoyaltyRewardResponse,
)
from app.services import loyalty_service as svc

router = APIRouter(prefix="/api", tags=["loyalty"])


@router.get("/loyalty")
async def get_loyalty(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> LoyaltyRewardResponse:
    reward = await svc.get_loyalty_reward(db, user_id)
    if reward is None:
        return LoyaltyRewardResponse.model_validate({"userId": user_id, "totalPoints": 0, "tier": "bronze"})
    return LoyaltyRewardResponse.model_validate(reward)


@router.get("/beneficiaries")
async def list_beneficiaries(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[BeneficiaryResponse]:
    beneficiaries = await svc.get_beneficiaries(db, user_id)
    return [BeneficiaryResponse.model_validate(b) for b in beneficiaries]


@router.post("/beneficiaries", status_code=201)
async def create_beneficiary(
    body: CreateBeneficiaryRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> BeneficiaryResponse:
    beneficiary = await svc.create_beneficiary(
        db, user_id, name=body.name, wallet_id=body.wallet_id, is_favorite=body.is_favorite
    )
    return BeneficiaryResponse.model_validate(beneficiary)


@router.get("/challenges")
async def list_challenges(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[ChallengeResponse]:
    challenges = await svc.get_challenges(db, user_id)
    return [ChallengeResponse.model_validate(c) for c in challenges]


@router.post("/challenges", status_code=201)
async def create_challenge(
    body: CreateChallengeRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> ChallengeResponse:
    challenge = await svc.create_challenge(
        db, user_id, title=body.title, description=body.description, target=body.target,
        current=body.current, reward=body.reward, completed=body.completed,
    )
    return ChallengeResponse.model_validate(challenge)
