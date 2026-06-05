from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.user import User
from app.schemas.judgment import (
    LegalReferenceCreate, LegalReferenceUpdate, LegalReferenceResponse, LegalReferenceListResponse,
    LegalValidityCheckRequest, LegalValidityCheckResponse, LawValidationDetail
)
from app.services.judgment_service import LegalReferenceService

router = APIRouter(prefix="/legal-references", tags=["legal-references"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


async def get_legal_reference_service(db: AsyncSession = Depends(get_db)) -> LegalReferenceService:
    return LegalReferenceService(db)


@router.post("", response_model=LegalReferenceResponse, status_code=201)
async def create_legal_reference(
    request: LegalReferenceCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    try:
        legal_ref = await service.create(request)
        await db.commit()
        await db.refresh(legal_ref)
        return LegalReferenceResponse.model_validate(legal_ref)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"创建法规失败: {str(e)}")


@router.put("/{reference_id}", response_model=LegalReferenceResponse)
async def update_legal_reference(
    reference_id: int,
    request: LegalReferenceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    legal_ref = await service.get_by_id(reference_id)
    if not legal_ref:
        raise HTTPException(status_code=404, detail="法规不存在")
    
    try:
        updated = await service.update(reference_id, request)
        await db.commit()
        await db.refresh(updated)
        return LegalReferenceResponse.model_validate(updated)
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新法规失败: {str(e)}")


@router.delete("/{reference_id}", status_code=204)
async def delete_legal_reference(
    reference_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    legal_ref = await service.get_by_id(reference_id)
    if not legal_ref:
        raise HTTPException(status_code=404, detail="法规不存在")
    
    try:
        success = await service.delete(reference_id)
        if not success:
            raise HTTPException(status_code=404, detail="法规不存在")
        await db.commit()
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"删除法规失败: {str(e)}")


@router.get("", response_model=LegalReferenceListResponse)
async def get_legal_references(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    reference_type: Optional[str] = Query(None, description="法规类型"),
    category: Optional[str] = Query(None, description="类别"),
    is_valid: Optional[bool] = Query(None, description="是否有效"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    db: AsyncSession = Depends(get_db),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    skip = (page - 1) * page_size
    total, items = await service.get_list(
        skip=skip,
        limit=page_size,
        reference_type=reference_type,
        category=category,
        is_valid=is_valid,
        keyword=keyword
    )
    
    response_items = [LegalReferenceResponse.model_validate(item) for item in items]
    
    return LegalReferenceListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=response_items
    )


@router.get("/{reference_id}", response_model=LegalReferenceResponse)
async def get_legal_reference(
    reference_id: int,
    db: AsyncSession = Depends(get_db),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    legal_ref = await service.get_by_id(reference_id)
    if not legal_ref:
        raise HTTPException(status_code=404, detail="法规不存在")
    return LegalReferenceResponse.model_validate(legal_ref)


@router.post("/check-validity", response_model=LegalValidityCheckResponse)
async def check_legal_references_validity(
    request: LegalValidityCheckRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    try:
        refs = await service.check_validity(
            reference_ids=request.reference_ids,
            reference_numbers=request.reference_numbers,
            titles=request.titles
        )
        
        details = []
        valid_count = 0
        invalid_count = 0
        expired_count = 0
        amended_count = 0
        
        for ref in refs:
            detail = LawValidationDetail(
                reference_id=ref.id,
                title=ref.title,
                reference_number=ref.reference_number,
                is_valid=ref.is_valid,
                status=ref.status or "valid",
                expiry_date=ref.expiry_date,
                has_amendment=bool(ref.amendments and len(ref.amendments) > 0),
                latest_version=str(ref.version) if ref.version else None,
                issues=[]
            )
            
            if not ref.is_valid:
                invalid_count += 1
                detail.issues.append("该法规已失效")
                if ref.status == "expired":
                    expired_count += 1
                    detail.issues.append("该法规已过有效期")
                elif ref.status == "repealed":
                    detail.issues.append("该法规已被废止")
            else:
                valid_count += 1
            
            if detail.has_amendment:
                amended_count += 1
                latest_amendment = ref.amendments[-1] if ref.amendments else {}
                detail.latest_version = latest_amendment.get("version", str(ref.version))
                detail.issues.append(f"该法规已修订，最新版本为{detail.latest_version}")
            
            details.append(detail)
        
        suggestions = []
        if invalid_count > 0:
            suggestions.append(f"发现 {invalid_count} 条无效/失效法规")
        if expired_count > 0:
            suggestions.append(f"发现 {expired_count} 条已过期法规")
        if amended_count > 0:
            suggestions.append(f"发现 {amended_count} 条已修订法规")
        
        return LegalValidityCheckResponse(
            checked_count=len(refs),
            valid_count=valid_count,
            invalid_count=invalid_count,
            expired_count=expired_count,
            amended_count=amended_count,
            details=details,
            suggestions=suggestions
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"法规有效性检查失败: {str(e)}")


@router.post("/update-validity", response_model=dict)
async def update_legal_references_validity(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: LegalReferenceService = Depends(get_legal_reference_service)
):
    try:
        count = await service.update_validity_status()
        await db.commit()
        return {
            "message": f"已更新 {count} 条法规的有效性状态",
            "updated_count": count
        }
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"更新法规有效性失败: {str(e)}")
