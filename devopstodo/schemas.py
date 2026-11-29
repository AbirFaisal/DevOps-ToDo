"""Pydantic request models."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    key: Optional[str] = Field(default=None, max_length=10)
    description: str = Field(default="", max_length=2000)


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    key: Optional[str] = Field(default=None, max_length=10)
    description: Optional[str] = Field(default=None, max_length=2000)


class IssueCreate(BaseModel):
    finding: str = Field(min_length=1, max_length=300)
    repro: str = Field(default="", max_length=1000)
    details: str = Field(default="", max_length=20000)
    severity: Optional[str] = Field(default=None, max_length=40)
    status: Optional[str] = Field(default=None, max_length=40)


class IssueUpdate(BaseModel):
    finding: Optional[str] = Field(default=None, min_length=1, max_length=300)
    repro: Optional[str] = Field(default=None, max_length=1000)
    details: Optional[str] = Field(default=None, max_length=20000)
    severity: Optional[str] = Field(default=None, max_length=40)
    status: Optional[str] = Field(default=None, max_length=40)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=4, max_length=256)
    display_name: str = Field(default="", max_length=120)
    role: str = Field(default="user", max_length=10)


class UserUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=120)
    role: Optional[str] = Field(default=None, max_length=10)
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=4, max_length=256)


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    user_id: Optional[int] = None
