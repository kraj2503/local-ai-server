from fastapi import APIRouter

router = APIRouter()


@router.get(path="/health")
def healthy():
    return {"status": "healthy", "server": "local-LLM-server"}
