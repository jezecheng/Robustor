"""用户认证与管理 API"""

from __future__ import annotations

import hashlib
import base64
import binascii
import secrets
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.security.utils import get_authorization_scheme_param
from starlette.requests import Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import User, UserWrongProblem, new_id

router = APIRouter(prefix="/auth", tags=["auth"])


class UTF8HTTPBasic(HTTPBasic):
    """Keep Basic authentication, accepting UTF-8 credentials as advertised."""

    async def __call__(self, request: Request) -> HTTPBasicCredentials:
        scheme, value = get_authorization_scheme_param(request.headers.get("Authorization"))
        challenge = {"WWW-Authenticate": 'Basic charset="UTF-8"'}
        if scheme.lower() != "basic":
            raise HTTPException(401, "未登录", headers=challenge)
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
            username, separator, password = decoded.partition(":")
            if not separator:
                raise ValueError("missing credential separator")
        except (ValueError, UnicodeDecodeError, binascii.Error):
            raise HTTPException(401, "认证信息格式不正确", headers=challenge) from None
        return HTTPBasicCredentials(username=username, password=password)


security = UTF8HTTPBasic()


def hash_password(password: str) -> str:
    """简单的密码哈希（生产环境应使用 bcrypt）"""
    return hashlib.sha256(password.encode()).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    return hash_password(password) == password_hash


def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Session = Depends(get_session),
) -> User:
    """验证 HTTP Basic Auth 并返回当前用户"""
    user = session.query(User).filter(
        User.username == credentials.username,
        User.is_active == True,
    ).first()
    
    if not user or not verify_password(credentials.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Basic"},
        )
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    """要求管理员权限"""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要管理员权限",
        )
    return user


# ========== Schema ==========

class LoginResponse(BaseModel):
    id: str
    username: str
    display_name: str
    role: str


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime


class CreateUserRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: str = "user"


class UpdateUserRequest(BaseModel):
    display_name: str | None = None
    is_active: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str


# ========== 公开接口 ==========

@router.get("/me", response_model=LoginResponse)
def get_me(user: User = Depends(get_current_user)):
    """获取当前登录用户信息"""
    return LoginResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name or user.username,
        role=user.role,
    )


@router.post("/login", response_model=LoginResponse)
def login(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Session = Depends(get_session),
):
    """登录验证"""
    user = session.query(User).filter(
        User.username == credentials.username,
        User.is_active == True,
    ).first()
    
    if not user or not verify_password(credentials.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Basic"},
        )
    
    return LoginResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name or user.username,
        role=user.role,
    )


# ========== 管理员接口 ==========

@router.get("/users", response_model=list[UserOut])
def list_users(
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """列出所有用户（管理员）"""
    users = session.query(User).order_by(User.created_at.desc()).all()
    return [
        UserOut(
            id=u.id,
            username=u.username,
            display_name=u.display_name or u.username,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
        )
        for u in users
    ]


@router.post("/users", response_model=UserOut)
def create_user(
    request: CreateUserRequest,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """创建用户（管理员）"""
    # 检查用户名是否已存在
    existing = session.query(User).filter(User.username == request.username).first()
    if existing:
        raise HTTPException(400, f"用户名 {request.username} 已存在")
    
    # 验证角色
    if request.role not in ("admin", "user"):
        raise HTTPException(400, "角色只能是 admin 或 user")
    
    user = User(
        username=request.username,
        password_hash=hash_password(request.password),
        display_name=request.display_name or request.username,
        role=request.role,
    )
    session.add(user)
    session.commit()
    
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    request: UpdateUserRequest,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """更新用户信息（管理员）"""
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    
    if request.display_name is not None:
        user.display_name = request.display_name
    if request.is_active is not None:
        user.is_active = request.is_active
    
    session.commit()
    
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: str,
    request: ResetPasswordRequest,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """重置用户密码（管理员）"""
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    
    if len(request.new_password) < 6:
        raise HTTPException(400, "密码长度至少 6 位")
    
    user.password_hash = hash_password(request.new_password)
    session.commit()
    
    return {"success": True, "message": f"已重置用户 {user.username} 的密码"}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """删除用户（管理员）"""
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    
    if user.role == "admin":
        # 检查是否是最后一个管理员
        admin_count = session.query(User).filter(User.role == "admin").count()
        if admin_count <= 1:
            raise HTTPException(400, "不能删除最后一个管理员")
    
    # 删除用户的错题本记录
    session.query(UserWrongProblem).filter(UserWrongProblem.user_id == user_id).delete()
    session.delete(user)
    session.commit()
    
    return {"success": True, "message": f"已删除用户 {user.username}"}


# ========== 初始化管理员 ==========

def ensure_admin_user(session: Session) -> None:
    """确保存在默认管理员账户"""
    admin = session.query(User).filter(User.username == "admin").first()
    if not admin:
        admin = User(
            username="admin",
            password_hash=hash_password("admin123"),
            display_name="管理员",
            role="admin",
        )
        session.add(admin)
        session.commit()
        print("✓ 已创建默认管理员账户: admin / admin123")
