from fastapi import APIRouter, Depends
from app.core.security import AuthUser, FarmContext, UserRole, get_farm_context

router = APIRouter()


@router.get("/me")
async def get_current_user_profile(
    context: FarmContext = Depends(get_farm_context),
):
    current_user = context.user
    return {
        "id": current_user.id,
        "email": current_user.email,
        "farm_id": context.farm_id,
        "role": context.role.value,
        "permissions": {
            "can_manage_users": context.role in [UserRole.OWNER, UserRole.ADMIN],
            "can_view_financial_reports": context.role in [UserRole.OWNER, UserRole.ADMIN, UserRole.MANAGER],
            "can_record_payments": context.role in [UserRole.OWNER, UserRole.ADMIN, UserRole.MANAGER],
            "can_edit_operational_data": True,
        },
    }
