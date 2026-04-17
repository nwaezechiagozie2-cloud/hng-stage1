import sqlite3
import asyncio
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import httpx
from uuid6 import uuid7
from datetime import datetime, timezone

app = FastAPI()

# --- CORS ---
@app.middleware("http")
async def add_cors_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["Access-Control-Allow-Origin"] = "*"
    return response

# --- Database ---
conn = sqlite3.connect("profiles.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE,
    gender TEXT,
    gender_probability REAL,
    sample_size INTEGER,
    age INTEGER,
    age_group TEXT,
    country_id TEXT,
    country_probability REAL,
    created_at TEXT
)
""")
conn.commit()

# --- Helpers ---

def error_response(message: str, status_code: int):
    return JSONResponse(
        status_code=status_code,
        content={"status": "error", "message": message}
    )

def classify_age(age: int) -> str:
    if age <= 12:
        return "child"
    elif age <= 19:
        return "teenager"
    elif age <= 59:
        return "adult"
    else:
        return "senior"

def dict_from_row(row):
    keys = [
        "id", "name", "gender", "gender_probability", "sample_size",
        "age", "age_group", "country_id", "country_probability", "created_at"
    ]
    return dict(zip(keys, row))

async def fetch_apis(name: str):
    async with httpx.AsyncClient() as client:
        try:
            responses = await asyncio.gather(
                client.get(f"https://api.genderize.io?name={name}"),
                client.get(f"https://api.agify.io?name={name}"),
                client.get(f"https://api.nationalize.io?name={name}")
            )
            return responses[0].json(), responses[1].json(), responses[2].json()
        except Exception:
            # If request itself fails (network etc.)
            return None, None, None

@app.post("/api/profiles")
async def create_profile(body: dict):

    name = body.get("name")

    # Validation
    if name is None or name == "":
        return error_response("Missing or empty name", 400)

    if not isinstance(name, str):
        return error_response("Invalid type", 422)

    name = name.lower()

    # Idempotency check
    cursor.execute("SELECT * FROM profiles WHERE name = ?", (name,))
    existing = cursor.fetchone()

    if existing:
        return {
            "status": "success",
            "message": "Profile already exists",
            "data": dict_from_row(existing)
        }

    # Fetch APIs
    g, a, n = await fetch_apis(name)


    # If fetch failed entirely
    if g is None:
        return error_response("Genderize returned an invalid response", 502)

    # Validate Genderize
    if g.get("gender") is None or g.get("count") == 0:
        return error_response("Genderize returned an invalid response", 502)

    # Validate Agify
    if a.get("age") is None:
        return error_response("Agify returned an invalid response", 502)

    # Validate Nationalize
    countries = n.get("country", [])
    if not countries:
        return error_response("Nationalize returned an invalid response", 502)

    # Highest probability country
    top_country = max(countries, key=lambda x: x["probability"])

    profile = {
        "id": str(uuid7()),
        "name": name,
        "gender": g["gender"],
        "gender_probability": g["probability"],
        "sample_size": g["count"],
        "age": a["age"],
        "age_group": classify_age(a["age"]),
        "country_id": top_country["country_id"],
        "country_probability": top_country["probability"],
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    }

    # Save
    cursor.execute("""
    INSERT INTO profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, tuple(profile.values()))
    conn.commit()

    return {
        "status": "success",
        "data": profile
    }

@app.get("/api/profiles/{id}")
def get_profile(id: str):
    cursor.execute("SELECT * FROM profiles WHERE id = ?", (id,))
    row = cursor.fetchone()

    if not row:
        return error_response("Profile not found", 404)

    return {
        "status": "success",
        "data": dict_from_row(row)
    }

@app.get("/api/profiles")
def list_profiles(gender: str = None, country_id: str = None, age_group: str = None):

    query = "SELECT * FROM profiles WHERE 1=1"
    params = []

    if gender:
        query += " AND LOWER(gender) = LOWER(?)"
        params.append(gender)

    if country_id:
        query += " AND LOWER(country_id) = LOWER(?)"
        params.append(country_id)

    if age_group:
        query += " AND LOWER(age_group) = LOWER(?)"
        params.append(age_group)

    cursor.execute(query, params)
    rows = cursor.fetchall()

    data = []
    for r in rows:
        obj = dict_from_row(r)
        data.append({
            "id": obj["id"],
            "name": obj["name"],
            "gender": obj["gender"],
            "age": obj["age"],
            "age_group": obj["age_group"],
            "country_id": obj["country_id"]
        })

    return {
        "status": "success",
        "count": len(data),
        "data": data
    }

@app.delete("/api/profiles/{id}")
def delete_profile(id: str):

    cursor.execute("SELECT * FROM profiles WHERE id = ?", (id,))
    row = cursor.fetchone()

    if not row:
        return error_response("Profile not found", 404)

    cursor.execute("DELETE FROM profiles WHERE id = ?", (id,))
    conn.commit()

    return JSONResponse(status_code=204, content=None)