import os
from typing import Literal

from fastapi import FastAPI, Body, Response, status, HTTPException, Depends, Query

from uuid import UUID
import time
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.database import Base, engine, get_db
from backend.model import PostModel, UserModel, LikedModel
from backend.schema import PostCreate, PostResponse, PostHomeResponse, PostPatch
from backend.schema import CreateUser, UserResponse, LoginRequest, UserPosts, PostLikes
from backend.utils import hash_password
from backend.utils import verify_password
from backend.oauth import create_access_token, get_current_user, get_optional_user


app = FastAPI()

from fastapi.middleware.cors import CORSMiddleware

origins = [
    origin
    for item in os.getenv("CORS_ORIGINS", "https://penwell.olucodes.com").split(",")
    if (origin := item.strip())
]


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Has-More"],
)


def mark_liked(db: Session, posts, user):
    """Set liked_by_me on each post, using one query for the whole list."""
    if user is None or not posts:
        return
    liked_ids = set(db.scalars(
        select(LikedModel.post_id).where(
            LikedModel.user_id == user.id,
            LikedModel.post_id.in_([post.id for post in posts]))
    ))
    for post in posts:
        post.liked_by_me = post.id in liked_ids

def published_page(db: Session, response: Response, user, order, limit: int, offset: int):
    """One page of published posts. The X-Has-More header says if another page exists."""
    limit = min(limit, 50)
    posts = db.scalars(
        select(PostModel)
        .options(joinedload(PostModel.owner))
        .where(PostModel.published == True)
        .order_by(order, PostModel.id)
        .offset(offset)
        .limit(limit + 1)   # one extra, to see if there is a next page
    ).all()
    response.headers["X-Has-More"] = "true" if len(posts) > limit else "false"
    posts = posts[:limit]
    mark_liked(db, posts, user)
    return posts


@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/", response_model= list[PostHomeResponse])
async def home_page(response: Response,
              db: Session = Depends(get_db),
              current_user: UserModel | None = Depends(get_optional_user),
              limit: int = Query(10, ge=1),
              offset: int = Query(0, ge=0)):
    return published_page(db, response, current_user, PostModel.created_at.desc(), limit, offset)

@app.get("/posts", response_model=list[PostResponse])
async def get_posts(response: Response,
                db: Session = Depends(get_db),
                current_user: UserModel | None = Depends(get_optional_user),
                limit: int = Query(10, ge=1),
                offset: int = Query(0, ge=0),
                sort: Literal["newest", "most_liked"] = "most_liked"):
    order= PostModel.likes.desc() if sort == "most_liked" else PostModel.created_at.desc()
    return published_page(db, response, current_user, order, limit, offset)
    
def can_view(post, user):
    return post.published or (user is not None and post.user_id == user.id)

@app.get("/posts/{id}", response_model=PostResponse)
async def get_single_post(id: UUID, db: Session = Depends(get_db),
                          current_user: UserModel | None = Depends(get_optional_user)):
    post = db.query(PostModel).filter(PostModel.id == id).first()
    if post is None or not can_view(post, current_user):
        raise HTTPException(status_code=404, detail="Post not found")
    mark_liked(db, [post], current_user)
    return post

@app.post("/posts", status_code=status.HTTP_201_CREATED, response_model=PostResponse)
async def create_post(post:PostCreate, 
                db: Session = Depends(get_db),
                current_user: UserModel= Depends(get_current_user)):
    new_post = PostModel(**post.model_dump(), user_id= current_user.id) 
    db.add(new_post)
    db.commit()
    db.refresh(new_post)
    return (new_post)

@app.delete("/posts/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_post( id: UUID, 
                db: Session = Depends(get_db),
                current_user: UserModel = Depends(get_current_user)):
    post_query = db.query(PostModel).filter(PostModel.id == id)
    post = post_query.first()
    if post is None:
        raise HTTPException(
            status_code= status.HTTP_404_NOT_FOUND,
            detail= f"post with id: '{id}' not found"
            
        )
    
    if post.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail= "Unauthorized Action")    
    
    post_query.delete(synchronize_session=False)
    db.commit()
    return(Response(status_code=status.HTTP_204_NO_CONTENT))

@app.patch("/posts/{id}", status_code=status.HTTP_202_ACCEPTED, response_model=PostResponse)
async def update_post(id:UUID, 
                post_update:PostPatch, 
                db:Session = Depends(get_db),
                current_user: UserModel= Depends(get_current_user)):
    post_query = db.query(PostModel).filter(PostModel.id == id)
    post = post_query.first()
    
    if post is None:
        raise HTTPException (
            status_code = status.HTTP_404_NOT_FOUND,
            detail= f"Post with id {id} not found"
        )

    if post.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail= "Unauthorized Action"
        )

    changes = post_update.model_dump(exclude_unset = True)
    if changes:
        post_query.update(changes, synchronize_session = "fetch")
        db.commit()
    post = post_query.first()
    mark_liked(db, [post], current_user)
    return post

@app.post("/post/{id}/like")
async def like_post(id:UUID, 
              db:Session = Depends(get_db),
              current_user: UserModel= Depends(get_current_user)):
    
    post_query = db.query(PostModel).filter(PostModel.id == id)
    post = post_query.first()

    if post is None or not can_view(post, current_user):
        raise HTTPException (
            status_code = status.HTTP_404_NOT_FOUND,
            detail= f"Post with id {id} not found"
        )

    already_liked = db.query(LikedModel).filter(
        LikedModel.post_id == id,
        LikedModel.user_id == current_user.id
    ).first()
        
    if already_liked:
        db.delete(already_liked)
        post.likes -=1
        db.commit()
        return {"detail": "Post Successfully un-liked"}
    
    new_like = LikedModel(post_id = id, user_id= current_user.id)
    db.add(new_like)
    post.likes +=1
    db.commit()
    return {"detail": "Post liked successfully"}

# ----- User Path-----#

@app.post("/new_user", status_code=status.HTTP_201_CREATED, response_model= UserResponse)
async def create_user(post:CreateUser, db: Session = Depends(get_db)):
    user_data = post.model_dump()
    user_data["password"] = hash_password(user_data["password"])
    new_user = UserModel(**user_data)
    # post.password = hash_password(post.password)
    # new_user = UserModel(**post.model_dump()) 
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already exists"
        )
    db.refresh(new_user)
    return (new_user)

@app.post("/login")
async def login(credentials: LoginRequest, db: Session = Depends(get_db)):
    column = UserModel.email if "@" in credentials.identifier else UserModel.username
    user = db.query(UserModel).filter(column == credentials.identifier).first()
    
    if not user or not verify_password(credentials.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    token = create_access_token(data={"sub": str(user.id)})
        
    return {"access_token": token, "token_type": "bearer"}

@app.get("/user/posts/{id}", response_model=UserPosts)
async def get_user_posts_history(id: UUID, 
                            db: Session= Depends(get_db),
                            current_user: UserModel= Depends(get_current_user)):
    
    user_query = db.query(UserModel).filter(UserModel.id == id)
    user = user_query.first()
    
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User Not found"
        )
        
    if id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail= "Unathorized Action"
        )
        
    mark_liked(db, user.posts, current_user)
    return user

@app.get("/user/me", response_model=UserResponse)
async def get_user_profile(current_user: UserModel= Depends(get_current_user)):
    
    return current_user
    

