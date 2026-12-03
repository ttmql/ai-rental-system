import json
import os
from typing import Annotated
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field, StringConstraints

DISTRICTS = ("西湖区", "滨江区", "拱墅区")


class SearchIntent(BaseModel):
    district: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None = None
    max_rent: int | None = Field(default=None, gt=0, le=1_000_000)
    rooms: int | None = Field(default=None, ge=1, le=20)


def extract_intent(message, api_key):
    payload = {
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": 250,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是杭州租房需求解析助手。只把用户明确指定的条件提取为 JSON。"
                    "格式为 {\"district\":\"滨江区\",\"max_rent\":3000,\"rooms\":2}。"
                    "district 是用户说出的行政区全名；max_rent 是最高月租（元）；"
                    "rooms 是卧室数。用户未给出或明确不限的值填 null。"
                    "保留用户明确指定的非演示区名，不要猜测、放宽条件或生成房源。"
                ),
            },
            {"role": "user", "content": message},
        ],
    }
    request = Request(
        "https://api.deepseek.com/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        result = json.load(response)
    return SearchIntent.model_validate_json(result["choices"][0]["message"]["content"])
