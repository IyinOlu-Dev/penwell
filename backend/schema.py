from pydantic import BaseModel, Field, EmailStr, computed_field
from datetime import datetime
from typing import Optional
from decimal import Decimal
from uuid import UUID


WORDS_PER_MINUTE = 220
SNIPPET_LENGTH = 160

def reading_minutes(text: str) -> int:
    return max(1, round(len(text.split()) / WORDS_PER_MINUTE))

def make_snippet(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= SNIPPET_LENGTH:
        return text
    # Drop the last, possibly cut-off, word
    return text[:SNIPPET_LENGTH].rsplit(" ", 1)[0] + "..."


class PostCreate(BaseModel):
    title :str = Field(min_length=3, max_length=100)
    content: str = Field(min_length=10, max_length=50000)
    published : bool = False
        
class PostResponse(BaseModel):
    id:UUID
    title: str
    content: str
    published: bool
    likes: int = 0
    liked_by_me: bool = False
    created_at: datetime
    user_id: UUID
    author: str | None

    @computed_field
    @property
    def read_minutes(self) -> int:
        return reading_minutes(self.content)
    
    model_config= {"from_attributes": True}
        
class PostHomeResponse(BaseModel):
    id: UUID
    user_id: UUID
    author: str | None
    title:str 
    content: str = Field(exclude=True)
    created_at: datetime
    likes: int = 0
    liked_by_me: bool = False
    
    @computed_field
    @property
    def snippet (self) -> str:
        return make_snippet(self.content)

    @computed_field
    @property
    def read_minutes(self) -> int:
        return reading_minutes(self.content)

    model_config= {"from_attributes": True}
    
class PostPatch(BaseModel):
    title: str=Field(default=None, min_length=3, max_length=100)
    content: str =Field (default=None, min_length=10, max_length=50000)
    published: bool = None
    
class PostLikes(BaseModel):
    id: UUID
    user_id : UUID
    likes: int = 0
    
    model_config= {"from_attributes": True}
        
    # -----User Database----#  
    
class CreateUser(BaseModel):
    username: str = Field(min_length=3, max_length=30, pattern=r"^[a-zA-Z0-9_-]+$")
    email: EmailStr
    password: str = Field(min_length=8, max_length=100)

class UserResponse(BaseModel):
    id: UUID
    username: str 
    email: str
    created_at: datetime

    model_config= {"from_attributes": True}
        
class LoginRequest(BaseModel):
    identifier: str
    password: str
    

class UserPosts(UserResponse):
    posts: list[PostResponse] = []
    
    model_config= {"from_attributes": True}
