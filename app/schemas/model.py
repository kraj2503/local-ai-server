from pydantic import BaseModel, Field


class ModelInfo(BaseModel):
    name: str
    supports_thinking: bool = False
    default_reasoning: bool | str = False
    is_embedding: bool = False


class ModelListResponse(BaseModel):
    models: list[ModelInfo]
    default_model: str
    default_temperature: float = Field(ge=0, le=2)
    default_num_predict: int = Field(ge=1, le=8192)
