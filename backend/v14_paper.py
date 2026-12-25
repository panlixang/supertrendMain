"""ETH V14-A paper-only API. No exchange account or order client."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from eth_api import Command
import v6_paper as shared
import v14_strategy as strategy
import wave_paper

DB = Path(__file__).with_name('eth-v14-paper.sqlite3')
router = APIRouter(prefix='/api/eth-v14-paper', tags=['ETH V14-A paper'])


def transaction(change=None):
    return shared.transaction(change, DB, strategy.initial)


@router.get('')
def status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return transaction()


@router.post('')
def update(body: Command, request: Request):
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, '请使用同源页面')
    try:
        return transaction(lambda a: shared.control(
            a, body.action, body.revision, body.amount, strategy))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


async def worker():
    tasks = [
        asyncio.create_task(shared.worker([(transaction, strategy), (shared.transaction, None)])),
        asyncio.create_task(wave_paper.worker()),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(worker())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


app = FastAPI(lifespan=lifespan)
app.include_router(router)
app.include_router(shared.router)
app.include_router(wave_paper.router)
if (shared.dist/'assets').is_dir():
    app.mount('/assets', StaticFiles(directory=shared.dist/'assets'))

    @app.get('/k-structure')
    @app.get('/')
    def page():
        html = (shared.dist/'index.html').read_text(encoding='utf-8')
        return HTMLResponse(html.replace('<body>', '<body data-v6-only="v14">'),
                            headers={'Cache-Control':'no-cache'})

