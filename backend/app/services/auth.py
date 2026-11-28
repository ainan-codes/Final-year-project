"""Authentication service."""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_access_token,
    create_refresh_token,
    get_password_hash,
    verify_password,
    verify_token,
)
from app.models.user import User
from app.schemas.auth import Token, UserRegister
from app.schemas.user import UserUpdate


class AuthService:
    """Service for database-backed authentication and profile management."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def register(self, data: UserRegister) -> User:
        """Register a new clinician account in the database."""
        email_clean = (data.email or "").strip().lower()
        existing = await self.get_user_by_email(email_clean)
        if existing:
            raise ValueError("Email already registered")

        hashed = await asyncio.to_thread(get_password_hash, data.password)
        user = User(
            id=uuid.uuid4(),
            email=email_clean,
            hashed_password=hashed,
            name=data.name,
            phone=data.phone,
            hospital_name=data.hospital_name,
            qualification=data.qualification,
            is_active=True,
            is_verified=True,
            created_at=datetime.now(timezone.utc),
        )

        self.db.add(user)
        try:
            await self.db.commit()
            await self.db.refresh(user)
        except Exception:
            await self.db.rollback()
            raise

        return user

    async def authenticate(self, email: str, password: str) -> Optional[User]:
        """Authenticate a user strictly by email and verified bcrypt password hash."""
        email_clean = (email or "").strip().lower()
        if not email_clean or not password:
            return None

        user = await self.get_user_by_email(email_clean)
        if user is None:
            return None

        if not await asyncio.to_thread(verify_password, password, user.hashed_password):
            return None

        return user

    async def get_user_by_email(self, email: str) -> Optional[User]:
        """Get user by normalized email."""
        email_clean = (email or "").strip().lower()
        if not email_clean:
            return None
        result = await self.db.execute(select(User).where(User.email == email_clean))
        return result.scalar_one_or_none()

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        """Get user by UUID."""
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    def create_tokens(self, user: User) -> Token:
        """Create access and refresh tokens for a user."""
        access_token = create_access_token(subject=str(user.id))
        refresh_token = create_refresh_token(subject=str(user.id))

        return Token(
            access_token=access_token,
            refresh_token=refresh_token,
        )

    async def refresh_tokens(self, refresh_token: str) -> Optional[Token]:
        """Refresh access token using a valid refresh token."""
        user_id = verify_token(refresh_token, token_type="refresh")
        if user_id is None:
            return None

        try:
            user_uuid = UUID(user_id)
        except ValueError:
            return None

        user = await self.get_user_by_id(user_uuid)
        if user is None or not user.is_active:
            return None

        return self.create_tokens(user)

    async def update_profile(self, user: User, data: UserUpdate) -> User:
        """Update clinician profile fields and persist to database."""
        update_data = data.model_dump(exclude_unset=True)
        for field, value in update_data.items():
            setattr(user, field, value)

        try:
            await self.db.commit()
            await self.db.refresh(user)
        except Exception:
            await self.db.rollback()
            raise

        return user

    async def change_password(
        self,
        user: User,
        current_password: str,
        new_password: str,
    ) -> bool:
        """Change user password after verifying current password."""
        if not await asyncio.to_thread(verify_password, current_password, user.hashed_password):
            return False

        user.hashed_password = await asyncio.to_thread(get_password_hash, new_password)
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        return True
