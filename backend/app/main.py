from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import ROOT, settings
from .ingest import garmin_sync

DIST = ROOT / "frontend" / "dist"


def _scheduled_sync():
    from . import db
    try:
        with db.session() as c:
            garmin_sync.sync(c)
    except Exception:
        pass  # surfaced via /api/status on the next manual sync


@asynccontextmanager
async def lifespan(app: FastAPI):
    sched = None
    if garmin_sync.has_tokens():
        from apscheduler.schedulers.background import BackgroundScheduler
        sched = BackgroundScheduler()
        sched.add_job(_scheduled_sync, "cron", hour=settings.sync_hour, minute=15)
        sched.start()
    yield
    if sched:
        sched.shutdown(wait=False)


app = FastAPI(title="dbdt", lifespan=lifespan)
app.include_router(router)

if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
else:
    @app.get("/")
    def frontend_missing():
        return HTMLResponse("<body style='font:16px system-ui;max-width:640px;margin:60px auto'><h2>The web interface isn't built yet</h2>"
                            "<p>Run <code>cd frontend &amp;&amp; pnpm install &amp;&amp; pnpm build</code>, then reload. "
                            "Or use <code>./run.sh</code>, which does it for you.</p><p>The API is running: see <a href='/docs'>/docs</a>.</p></body>")
