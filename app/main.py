from fastapi import FastAPI

from app.api.routers.font_search import router

app = FastAPI(title="글자로")
app.include_router(router)
