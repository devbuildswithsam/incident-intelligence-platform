"""User management for admins (OPS-86): GET/POST /api/users, PATCH /api/users/{id},
POST /api/users/{id}/password.

Every route here is admin-only (`@role(Role.ADMIN)`), and every change is
audited. Password hashes never leave the backend.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.models.user import Role
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService

router = APIRouter(prefix="/users", tags=["users"])


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=100)
    display_name: str | None = Field(default=None, max_length=100)
    role: Role = Role.ENGINEER
    password: str = Field(min_length=1, max_length=1024)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    role: Role | None = None
    is_active: bool | None = None


class PasswordSet(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


def get_service(db: Annotated[Session, Depends(get_db)]) -> AuthService:
    return AuthService(db)


Service = Annotated[AuthService, Depends(get_service)]


@router.get("")
@requires(Permission.USER_MANAGE)
def list_users(db: Annotated[Session, Depends(get_db)]) -> list[UserRead]:
    return [UserRead.model_validate(user) for user in UserRepository(db).list_all()]


@router.post("", status_code=status.HTTP_201_CREATED)
@requires(Permission.USER_MANAGE)
def create_user(body: UserCreate, service: Service) -> UserRead:
    """409 if the email exists; 422 if the password is weaker than the rules."""
    user = service.create_user(body.email, body.password, body.role, body.display_name)
    return UserRead.model_validate(user)


@router.patch("/{user_id}")
@requires(Permission.USER_MANAGE)
def update_user(user_id: int, body: UserUpdate, service: Service) -> UserRead:
    """Change the name, role or active flag. Deactivating ends the user's sessions.
    409 when it would leave no active admin."""
    user = service.update_user(
        user_id, display_name=body.display_name, role=body.role, is_active=body.is_active
    )
    return UserRead.model_validate(user)


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
@requires(Permission.USER_MANAGE)
def set_password(user_id: int, body: PasswordSet, service: Service) -> None:
    """Set a new password (e.g. a forgotten one). Ends the user's sessions."""
    service.set_password(service.get_user(user_id), body.password)
