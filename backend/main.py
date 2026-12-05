from fastapi import FastAPI

from backend.api.font_search import router

app = FastAPI(title="글자로")
app.include_router(router)
