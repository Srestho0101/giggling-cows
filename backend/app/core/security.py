import enum
import uuid
from typing import AsyncGenerator, List, Optional
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.core.config import settings
from app.core.database import get_db, tenant_farm_id
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

security_scheme = HTTPBearer(auto_error=False)


class UserRole(str, enum.Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    DATA_ENTRY = "data_entry"


class AuthUser(BaseModel):
    id: uuid.UUID
    email: Optional[str] = None
    aud: Optional[str] = None


class FarmContext(BaseModel):
    user: AuthUser
    farm_id: uuid.UUID
    role: UserRole


def decode_supabase_jwt(token: str) -> dict:
    # Development tokens identify fixed local accounts; their role is stored
    # in the local membership table, never in the token.
    if settings.DEBUG and token.startswith("dev-user:"):
        local_users = {
            "admin": "00000000-0000-0000-0000-000000000001",
            "data_entry": "00000000-0000-0000-0000-000000000002",
            "manager": "00000000-0000-0000-0000-000000000003",
        }
        user_id = local_users.get(token.split(":", 1)[1])
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unknown development account",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return {
            "sub": user_id,
            "email": f"{token.split(':', 1)[1]}@cowfarm.local",
        }

    try:
        payload = jwt.decode(
            token,
            settings.SUPABASE_JWT_SECRET,
            algorithms=[settings.SUPABASE_JWT_ALGORITHM],
            options={"verify_aud": False},
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.PyJWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Could not validate credentials: {str(e)}",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
) -> AuthUser:
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_supabase_jwt(credentials.credentials)
    user_id_str = payload.get("sub")
    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing user subject",
        )

    try:
        user_id = uuid.UUID(str(user_id_str))
    except ValueError:
        user_id = uuid.uuid5(uuid.NAMESPACE_DNS, str(user_id_str))

    return AuthUser(
        id=user_id,
        email=payload.get("email"),
        aud=payload.get("aud"),
    )


def require_roles(allowed_roles: List[UserRole]):
    async def role_checker(context: FarmContext = Depends(get_farm_context)) -> AuthUser:
        effective_allowed_roles = set(allowed_roles)
        if UserRole.ADMIN in effective_allowed_roles:
            effective_allowed_roles.add(UserRole.OWNER)
        if context.role not in effective_allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation not permitted. Required roles: {[r.value for r in allowed_roles]}",
            )
        return context.user

    return role_checker


async def get_farm_context(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AsyncGenerator[FarmContext, None]:
    from app.models.tenant import Farm, FarmMembership

    subject = str(current_user.id)
    membership = await db.scalar(
        select(FarmMembership).where(
            FarmMembership.user_subject == subject,
            FarmMembership.invitation_state == "active",
        )
    )

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active farm membership for this account",
        )

    try:
        role = UserRole(str(membership.role).lower())
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid farm membership role",
        )

    farm = await db.get(Farm, membership.farm_id)
    if farm is None or farm.lifecycle_state != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Farm is not active",
        )

    previous_farm_id = db.info.get("tenant_farm_id")
    if previous_farm_id is not None and previous_farm_id != membership.farm_id:
        db.expunge_all()
    db.info["tenant_farm_id"] = membership.farm_id
    token = tenant_farm_id.set(membership.farm_id)
    try:
        yield FarmContext(user=current_user, farm_id=membership.farm_id, role=role)
    finally:
        tenant_farm_id.reset(token)
