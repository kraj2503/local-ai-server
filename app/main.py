from fastapi import FastAPI 

app = FastAPI()

@app.get(path ="/")
def healthy():
    return {
        "status": "healthy",
        "server": "local-LLM-server"
    }
    
    