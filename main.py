from fastapi import FastAPI
from routes import products, auth

app = FastAPI()

app.include_router(products.router)
app.include_router(auth.router)

@app.get("/")
def home():
    return {
        "message": "Welcome to StockFlow API"
    }

@app.get("/about")
def about():
    return {
        "project": "StockFlow API",
        "developer": "Nythan John Rivera"
    }
