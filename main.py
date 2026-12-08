from fastapi import FastAPI, HTTPException, Depends
from sqlalchemy import URL
from sqlmodel import SQLModel, Field, Session, create_engine, select
from pwdlib import PasswordHash
import jwt
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from datetime import datetime, timedelta, timezone
import uuid
password_hash = PasswordHash.recommended()

import os
from dotenv import load_dotenv

load_dotenv()
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")

if not JWT_SECRET_KEY:
    raise RuntimeError("JWT_SECRET_KEY is missing from .env")

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

# Database URL
DATABASE_URL = URL.create(
    "postgresql+psycopg",
    username=os.getenv("DB_USERNAME"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST"),
    port=int(os.getenv("DB_PORT")),
    database=os.getenv("DB_NAME")
)

engine = create_engine(DATABASE_URL, echo=True)


# Session
def get_session():
    with Session(engine) as session:
        yield session


app = FastAPI()
bearer_scheme = HTTPBearer()


# Password Hashing
def hash_password(password: str):
    return password_hash.hash(password)


# Create Token
def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )
    to_encode.update({
        "exp": expire,
         "type": "access",
        "jti": str(uuid.uuid4())
    })

    encoded_jwt = jwt.encode(
        to_encode,
        JWT_SECRET_KEY,
        algorithm=ALGORITHM
    )
    return encoded_jwt
# Refresh Token 
def create_refresh_token(data: dict):
    to_encode = data.copy()

    expire = datetime.now(timezone.utc) + timedelta(days=7)

    to_encode.update({
        "exp": expire,
        "type": "refresh",
        "jti": str(uuid.uuid4())
    })

    encoded_jwt = jwt.encode(
        to_encode,
        JWT_SECRET_KEY,
        algorithm=ALGORITHM
    )

    return encoded_jwt


# User Create
class user_create(SQLModel):
    email: str
    password: str


# User Login
class user_login(SQLModel):
    email: str
    password: str
# model revoked

class RevokedToken(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    jti: str = Field(unique=True, index=True)
    expires_at: datetime
    
#creating a helper function

def is_token_revoked(jti: str, session: Session):
    revoked_token = session.exec(
        select(RevokedToken).where(
            RevokedToken.jti == jti
        )
    ).first()

    return revoked_token is not None
# Book Table
class Book(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    author: str
    category: str
    price: float
    available: bool


# User Table
class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    email: str
    hashed_password: str
    role: str = "user"


SQLModel.metadata.create_all(engine)

# current user

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    session: Session = Depends(get_session)
):
    token = credentials.credentials

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM]
        )

        email = payload.get("sub")
        jti = payload.get("jti")

        if email is None or payload.get("type") != "access":
            raise HTTPException(
                status_code=401,
                detail="Invalid access token"
            )

        if not jti or is_token_revoked(jti, session):
            raise HTTPException(
                status_code=401,
                detail="Token has been revoked or is invalid"
            )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )

    user = session.exec(
        select(User).where(User.email == email)
    ).first()

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="User not found"
        )

    return user

# required role
def require_role(required_role:str):
    def role_checker(current_user: User = Depends(get_current_user)):
        #get_current_user() verifies the JWT and fetches the logged-in user.
        #current_user contains that user database details, including their role.
        if current_user.role != required_role:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to perform this action"
            )
        return current_user
    return role_checker

#for admin 
@app.get("/admin/dashboard")
def admin_dashboard(
    current_user: User = Depends(require_role("admin"))
):
    return {
        "message": "Welcome to Admin Dashboard",
        "admin": current_user.email
    } 

# Login
@app.post("/login")
def login_user(
    user: user_login,
    session: Session = Depends(get_session)
):
    existing_user = session.exec(
        select(User).where(User.email == user.email)
    ).first()

    if not existing_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )

    if not password_hash.verify(
        user.password,
        existing_user.hashed_password
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )

    access_token = create_access_token(
        data={"sub": existing_user.email}
    )

    refresh_token = create_refresh_token(
        data={"sub": existing_user.email}
    )

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer"
    }
class RefreshTokenRequest(SQLModel):
    refresh_token: str
    
class LogoutRequest(SQLModel):
    access_token: str
    refresh_token: str
    
#logout
@app.post("/logout")
def logout_user(
    request: LogoutRequest,
    session: Session = Depends(get_session)
):
    try:
        # Verify access token signature
        access_payload = jwt.decode(
            request.access_token,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM],
            options={"verify_exp": False}
        )

        # Verify refresh token
        refresh_payload = jwt.decode(
            request.refresh_token,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM]
        )

        # Check token types and user identity
        if (
            access_payload.get("type") != "access"
            or refresh_payload.get("type") != "refresh"
            or access_payload.get("sub") != refresh_payload.get("sub")
        ):
            raise HTTPException(
                status_code=401,
                detail="Invalid tokens"
            )

        access_jti = access_payload.get("jti")
        refresh_jti = refresh_payload.get("jti")

        if not access_jti or not refresh_jti:
            raise HTTPException(
                status_code=401,
                detail="Token ID missing"
            )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid token"
        )

    # Store both tokens in revoked-token table
    tokens = [
        (access_jti, access_payload["exp"]),
        (refresh_jti, refresh_payload["exp"])
    ]

    for jti, exp in tokens:

        existing_token = session.exec(
            select(RevokedToken).where(
                RevokedToken.jti == jti
            )
        ).first()

        if not existing_token:
            revoked_token = RevokedToken(
                jti=jti,
                expires_at=datetime.fromtimestamp(
                    exp, timezone.utc
                )
            )

            session.add(revoked_token)

    session.commit()

    return {
        "message": "Logged out successfully"
    }    
    
#refresh

@app.post("/refresh")
def refresh_access_token(
    request: RefreshTokenRequest,
    session: Session = Depends(get_session)
):
    try:
        payload = jwt.decode(
            request.refresh_token,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM]
        )

        email = payload.get("sub")
        token_type = payload.get("type")
        jti = payload.get("jti")

        if email is None or token_type != "refresh":
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token"
            )

        # Check token revocation
        if not jti or is_token_revoked(jti, session):
            raise HTTPException(
                status_code=401,
                detail="Refresh token has been revoked"
            )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired refresh token"
        )

    user = session.exec(
        select(User).where(User.email == email)
    ).first()

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="User not found"
        )

    new_access_token = create_access_token(
        data={"sub": user.email}
    )

    return {
        "access_token": new_access_token,
        "token_type": "bearer"
    }
    
# Register

@app.post("/register")
def register_user(
    user: user_create,
    session: Session = Depends(get_session)
    
):
    existing_user = session.exec(
        select(User).where(User.email == user.email)
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=400,
            detail="User already exists"
        )

    hashed_password = hash_password(user.password)

    new_user = User(
        email=user.email,
        hashed_password=hashed_password
    )

    session.add(new_user)
    session.commit()
    session.refresh(new_user)
    return {
        "message": "User registered successfully",
        "email": new_user.email
    }

# CREATE BOOK
@app.post("/books")
def create_book(
    book: Book,
    session: Session = Depends(get_session),
    current_user: User = Depends(require_role("admin"))
):
    session.add(book)
    session.commit()
    session.refresh(book)

    return book


# GET ALL BOOKS

@app.get("/books")
def get_books(
    session: Session = Depends(get_session),
     current_user: User = Depends(require_role("admin"))
):
    books = session.exec(select(Book)).all()
    return books


# GET BOOK BY ID
@app.get("/books/{book_id}")
def get_book_by_id(
    book_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(require_role("admin"))
):
    book = session.get(Book, book_id)

    if book is None:
        raise HTTPException(
            status_code=404,
            detail="book not found"
        )

    return book


# UPDATE BOOK
@app.put("/books/{book_id}")
def update_book(
    book_id: int,
    updated_book: Book,
    session: Session = Depends(get_session),
    current_user: User = Depends(require_role("admin"))
):
    book = session.get(Book, book_id)

    if book is None:
        raise HTTPException(
            status_code=404,
            detail="book not found"
        )

    book.title = updated_book.title
    book.author = updated_book.author
    book.category = updated_book.category
    book.price = updated_book.price
    book.available = updated_book.available

    session.add(book)
    session.commit()
    session.refresh(book)

    return book


# DELETE BOOK
@app.delete("/books/{book_id}")
def delete_book(
    book_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(require_role("admin"))
):
    book = session.get(Book, book_id)

    if book is None:
        raise HTTPException(
            status_code=404,
            detail="book not found"
        )

    session.delete(book)
    session.commit()

    return {"message": "Book deleted successfully"}

