from fastapi import APIRouter, HTTPException, Response, Request
from pydantic import BaseModel
from typing import Literal
from eth_service import transaction, control

router = APIRouter(prefix='/api/eth-paper', tags=['ETH paper'])


class Command(BaseModel):
    action: Literal['start','stop','flat','reset']
    revision: int
    amount: float | None = None


def view(a):
    actual=a.pop('actual')
    return {**a,**actual}


@router.get('')
def status(response: Response):
    response.headers['Cache-Control']='no-store'
    return view(transaction())


@router.post('')
def update(body: Command, request: Request):
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(status_code=403, detail='请使用同源模拟页面')
    try:
        return view(transaction(lambda a:control(a,body.action,body.revision,body.amount)))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
