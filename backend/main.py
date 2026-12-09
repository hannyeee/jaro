from fastapi import FastAPI

from backend.api.font_search import router
from backend.api.search_feedback import router as feedback_router
from backend.api.search_jobs import router as jobs_router

app = FastAPI(title="글자로")
app.include_router(router)
app.include_router(feedback_router)
app.include_router(jobs_router)
