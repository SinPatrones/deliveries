from fastapi import FastAPI, APIRouter, Depends, HTTPException, status, Response, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, validator
from typing import List, Optional
import uuid
from datetime import datetime, timezone, timedelta
import secrets
import string
import httpx

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# Security
security = HTTPBearer()

# Define Models
class Admin(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    email: str
    name: str
    session_token: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class User(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    dni: str
    first_name: str
    last_name: str
    email: str
    address: str
    password: str  # Auto-generated
    color: str  # For calendar display
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    
    @validator('dni')
    def validate_dni(cls, v):
        if not v.isdigit() or len(v) != 8:
            raise ValueError('DNI debe tener exactamente 8 dígitos')
        return v

class UserCreate(BaseModel):
    dni: str
    first_name: str
    last_name: str
    email: str
    address: str
    
    @validator('dni')
    def validate_dni(cls, v):
        if not v.isdigit() or len(v) != 8:
            raise ValueError('DNI debe tener exactamente 8 dígitos')
        return v

class UserResponse(BaseModel):
    id: str
    dni: str
    first_name: str
    last_name: str
    email: str
    address: str
    color: str
    created_at: datetime

class Schedule(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    date: str  # YYYY-MM-DD format
    start_time: str  # HH:MM format
    end_time: str  # HH:MM format
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ScheduleCreate(BaseModel):
    user_id: str
    date: str
    start_time: str
    end_time: str

class ScheduleResponse(BaseModel):
    id: str
    user_id: str
    user_name: str
    user_color: str
    date: str
    start_time: str
    end_time: str
    created_at: datetime

class SessionData(BaseModel):
    session_id: str

# Generate random password
def generate_password(length=12):
    characters = string.ascii_letters + string.digits + "!@#$%^&*"
    return ''.join(secrets.choice(characters) for _ in range(length))

# Color palette for users
USER_COLORS = [
    "#FF6B6B", "#4ECDC4", "#45B7D1", "#96CEB4", "#FFEAA7",
    "#DDA0DD", "#98D8C8", "#F7DC6F", "#BB8FCE", "#85C1E9",
    "#F8C471", "#82E0AA", "#F1948A", "#85C1E9", "#D2B4DE",
    "#A3E4D7", "#F9E79F", "#D5DBDB", "#FADBD8", "#D6EAF8"
]

# Auth middleware
async def get_current_admin(credentials: HTTPAuthorizationCredentials = Depends(security)):
    try:
        token = credentials.credentials
        admin = await db.admins.find_one({"session_token": token})
        if not admin:
            raise HTTPException(status_code=401, detail="Invalid authentication credentials")
        return Admin(**admin)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

# Authentication endpoints
@api_router.post("/auth/session")
async def authenticate_session(session_data: SessionData, response: Response):
    try:
        async with httpx.AsyncClient() as client:
            headers = {"X-Session-ID": session_data.session_id}
            auth_response = await client.get(
                "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data",
                headers=headers
            )
            
            if auth_response.status_code != 200:
                raise HTTPException(status_code=401, detail="Invalid session")
            
            user_data = auth_response.json()
            
            # Check if admin already exists
            existing_admin = await db.admins.find_one({"email": user_data["email"]})
            
            if not existing_admin:
                # Create new admin
                admin_data = {
                    "id": str(uuid.uuid4()),
                    "email": user_data["email"],
                    "name": user_data["name"],
                    "session_token": user_data["session_token"],
                    "created_at": datetime.now(timezone.utc)
                }
                await db.admins.insert_one(admin_data)
            else:
                # Update session token
                await db.admins.update_one(
                    {"email": user_data["email"]},
                    {"$set": {"session_token": user_data["session_token"]}}
                )
            
            # Set HTTP-only cookie
            response.set_cookie(
                key="session_token",
                value=user_data["session_token"],
                httponly=True,
                secure=True,
                samesite="none",
                max_age=7 * 24 * 60 * 60,  # 7 days
                path="/"
            )
            
            return {
                "message": "Authentication successful",
                "admin": {
                    "email": user_data["email"],
                    "name": user_data["name"]
                }
            }
            
    except httpx.RequestError:
        raise HTTPException(status_code=500, detail="Authentication service unavailable")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@api_router.get("/auth/me")
async def get_current_user(admin: Admin = Depends(get_current_admin)):
    return {"email": admin.email, "name": admin.name}

# User management endpoints
@api_router.post("/users", response_model=dict)
async def create_user(user_data: UserCreate, admin: Admin = Depends(get_current_admin)):
    try:
        # Check if DNI or email already exists
        existing_user = await db.users.find_one({"$or": [{"dni": user_data.dni}, {"email": user_data.email}]})
        if existing_user:
            raise HTTPException(status_code=400, detail="Usuario con este DNI o email ya existe")
        
        # Generate password and assign color
        password = generate_password()
        user_count = await db.users.count_documents({})
        color = USER_COLORS[user_count % len(USER_COLORS)]
        
        user = User(
            dni=user_data.dni,
            first_name=user_data.first_name,
            last_name=user_data.last_name,
            email=user_data.email,
            address=user_data.address,
            password=password,
            color=color
        )
        
        await db.users.insert_one(user.dict())
        
        return {
            "message": "Usuario creado exitosamente",
            "user": UserResponse(**user.dict()).dict(),
            "generated_password": password
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

@api_router.get("/users", response_model=List[UserResponse])
async def get_users(admin: Admin = Depends(get_current_admin)):
    try:
        users = await db.users.find().to_list(None)
        return [UserResponse(**user) for user in users]
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

@api_router.get("/users/{user_id}", response_model=UserResponse)
async def get_user(user_id: str, admin: Admin = Depends(get_current_admin)):
    try:
        user = await db.users.find_one({"id": user_id})
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        return UserResponse(**user)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

# Schedule management endpoints
@api_router.post("/schedules", response_model=dict)
async def create_schedule(schedule_data: ScheduleCreate, admin: Admin = Depends(get_current_admin)):
    try:
        # Verify user exists
        user = await db.users.find_one({"id": schedule_data.user_id})
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        
        # Check for conflicting schedules
        existing_schedule = await db.schedules.find_one({
            "user_id": schedule_data.user_id,
            "date": schedule_data.date
        })
        
        if existing_schedule:
            # Update existing schedule
            await db.schedules.update_one(
                {"id": existing_schedule["id"]},
                {"$set": {
                    "start_time": schedule_data.start_time,
                    "end_time": schedule_data.end_time
                }}
            )
            message = "Horario actualizado exitosamente"
        else:
            # Create new schedule
            schedule = Schedule(
                user_id=schedule_data.user_id,
                date=schedule_data.date,
                start_time=schedule_data.start_time,
                end_time=schedule_data.end_time
            )
            await db.schedules.insert_one(schedule.dict())
            message = "Horario creado exitosamente"
        
        return {"message": message}
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

@api_router.get("/schedules", response_model=List[ScheduleResponse])
async def get_schedules(admin: Admin = Depends(get_current_admin)):
    try:
        # Join schedules with user data
        pipeline = [
            {
                "$lookup": {
                    "from": "users",
                    "let": {"user_id": "$user_id"},
                    "pipeline": [
                        {"$match": {"$expr": {"$eq": ["$id", "$$user_id"]}}}
                    ],
                    "as": "user"
                }
            },
            {"$unwind": "$user"},
            {
                "$project": {
                    "id": 1,
                    "user_id": 1,
                    "date": 1,
                    "start_time": 1,
                    "end_time": 1,
                    "created_at": 1,
                    "user_name": {"$concat": ["$user.first_name", " ", "$user.last_name"]},
                    "user_color": "$user.color"
                }
            }
        ]
        
        schedules = await db.schedules.aggregate(pipeline).to_list(None)
        return [ScheduleResponse(**schedule) for schedule in schedules]
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

@api_router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, admin: Admin = Depends(get_current_admin)):
    try:
        result = await db.schedules.delete_one({"id": schedule_id})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Horario no encontrado")
        return {"message": "Horario eliminado exitosamente"}
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error interno del servidor")

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()