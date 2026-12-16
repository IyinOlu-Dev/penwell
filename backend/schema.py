from pydantic import BaseModel, Field, EmailStr, computed_field
from datetime import datetime
from typing import Optional
from decimal import Decimal
from uuid import UUID


class PostCreate(BaseModel):
    title :str
    content: str
    published : bool = False
        
class PostResponse(PostCreate):
    id:UUID
    created_at: datetime
    user_id: UUID
    
    model_config= {"from_attributes": True}
        
class PostHomeResponse(BaseModel):
    id: UUID
    user_id: UUID
    title:str = Field(min_length=3, max_length=100)
    content: str = Field(exclude=True, min_length=10, max_length=50000)
    created_at: datetime
    likes: int = 0
    
    @computed_field
    @property
    def snippet (self) -> str:
        if self.content and len (self.content) > 30:
            return f"{self.content[:30]}..."
        return self.content or ""
    model_config= {"from_attributes": True}
    
class PostPatch(BaseModel):
    title: str=Field(default=None, min_length=3, max_length=100)
    content: str =Field (default=None, min_length=10, max_length=50000)
    published: bool |None = None
    
class PostLikes(BaseModel):
    id: UUID
    user_id : UUID
    likes: int = 0
    
    model_config= {"from_attributes": True}
        
    # -----User Database----#  
    
class CreateUser(BaseModel):
    username: str 
    email: EmailStr
    password: str
    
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
