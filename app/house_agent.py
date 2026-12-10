import json

from pydantic import ValidationError

from . import external_houses
from .ai import SearchIntent, complete, search_prompt
from .db import search_available_houses


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_listings",
            "description": "按用户明确的条件查询站内房源和官网公寓目录，结果可在详情页预约看房。",
            "parameters": SearchIntent.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_listing_details",
            "description": "核对本次搜索返回的某个项目或房源的详细展示信息。",
            "parameters": {
                "type": "object",
                "properties": {"reference": {"type": "string", "description": "查询工具返回的 reference"}},
                "required": ["reference"],
                "additionalProperties": False,
            },
        },
    },
]


def _summary(item, external):
    if external:
        return {
            "reference": f"project:{item['project_id']}",
            "title": item["title"], "location": f"{item['city']}{item['district']}",
            "rent_from": item["rent_from"], "area_min": item["area_min"], "area_max": item["area_max"],
            "source": "官网公寓，价格为采集时的起租价",
        }
    return {
        "reference": f"house:{item['house_id']}", "title": item["title"],
        "location": item["district"], "monthly_rent": item["monthly_rent"],
        "room_type": item["room_type"], "area": item["area"],
        "source": "站内房源",
    }


def run_search(message, api_key):
    messages = [
        {"role": "system", "content": search_prompt()},
        {"role": "user", "content": message},
    ]
    trace, items, projects = [], [], []
    candidates = {}
    intent = SearchIntent()
    recommendation = ""

    for turn in range(4):
        tool_choice = "none" if turn == 3 else "auto"
        reply = complete(messages, api_key, TOOLS, tool_choice)
        calls = reply.get("tool_calls") or []
        if not calls or tool_choice == "none":
            if items or projects:
                recommendation = (reply.get("content") or "").strip()
            break
        if len(calls) > 4:
            raise ValueError("Too many listing tool calls.")
        messages.append({"role": "assistant", "content": reply.get("content"), "tool_calls": calls})
        for call in calls:
            function = call["function"]
            name = function["name"]
            try:
                args = json.loads(function["arguments"])
                if name == "search_listings":
                    parsed = SearchIntent.model_validate(args)
                    if not parsed.labels():
                        intent = parsed
                        items, projects = [], []
                        candidates = {}
                        raise ValueError("需要至少一个可查询条件。")
                    intent = parsed
                    items = search_available_houses(intent)
                    projects = external_houses.search_projects(intent)
                    visible = [(item, True) for item in projects[:6]] + [(item, False) for item in items[:6]]
                    summaries = [_summary(item, external) for item, external in visible]
                    candidates = {summary["reference"]: (item, external)
                                  for summary, (item, external) in zip(summaries, visible, strict=True)}
                    output = {"matches": summaries, "site_count": len(items), "official_count": len(projects)}
                    trace.append({"title": "查询房源", "input": "、".join(intent.labels()),
                                  "result": f"站内房源 {len(items)} 套，官网公寓 {len(projects)} 个。"})
                elif name == "get_listing_details" and isinstance(args, dict) and set(args) == {"reference"}:
                    reference = args["reference"]
                    if not isinstance(reference, str) or reference not in candidates:
                        raise ValueError("请使用本轮查询工具返回的房源编号。")
                    item, external = candidates[reference]
                    output = _summary(item, external)
                    fields = ("address", "features", "has_elevator") if external else (
                        "orientation", "decoration", "facilities", "has_elevator", "payment_terms", "available_date",
                    )
                    output.update({key: item[key] for key in fields if key in item})
                    trace.append({"title": "核对房源详情", "input": item["title"],
                                  "result": "已读取目录中的公开房源信息。"})
                else:
                    raise ValueError("未知工具或参数。")
            except (ValidationError, ValueError, TypeError) as error:
                output = {"error": str(error) if type(error) is ValueError else "工具参数无效。"}
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(output, ensure_ascii=False, default=str)})

    return items, projects, intent, trace, recommendation
