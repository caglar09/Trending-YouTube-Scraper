from typing import Literal
from fastapi import APIRouter,Request,Query,HTTPException
from .mcp_tokens import require_admin
from .activity import list_activity

router=APIRouter(prefix="/v1/logs",tags=["activity"])
@router.get("")
def logs(request:Request,days:int=Query(7,ge=1,le=7),
         source:Literal["worker","mcp","api","provider"]|None=None,
         outcome:Literal["success","error","blocked","info"]|None=None,
         actor_id:str|None=Query(None,max_length=100),
         correlation_id:str|None=Query(None,pattern=r"^[0-9a-fA-F-]{36}$"),
         text:str|None=Query(None,max_length=100),
         limit:int=Query(50,ge=1,le=100),
         before:str|None=Query(None,pattern=r"^[0-9]{1,15}:[0-9a-fA-F-]{36}$")):
    return list_activity(require_admin(request),days=days,source=source,outcome=outcome,actor_id=actor_id,
                         correlation_id=correlation_id,text=text,limit=limit,before=before)
