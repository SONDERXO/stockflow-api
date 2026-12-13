from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from routes import products, auth

app = FastAPI(title="StockFlow API")


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = [
        {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})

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
