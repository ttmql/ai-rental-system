import json
from decimal import Decimal
from operator import ge, gt, le, lt

from .db import ROOT_DIR


PROJECTS = {}
CITY_DISTRICTS = {}
for snapshot in sorted((ROOT_DIR / "app/data").glob("wowqu_*.json")):
    city_key = snapshot.stem.removeprefix("wowqu_")
    with snapshot.open(encoding="utf-8") as source:
        data = json.load(source)
    for project in data["projects"]:
        PROJECTS[project["project_id"]] = {
            **project, "city_key": city_key, "collected_on": data["collected_on"],
        }
    if data["projects"]:
        CITY_DISTRICTS[city_key] = (
            data["projects"][0]["city"], sorted({project["district"] for project in data["projects"]}),
        )
COMPARISONS = {">=": ge, ">": gt, "<=": le, "<": lt}
BUDGETS = {
    "under-2000": lambda rent: rent < 2000,
    "2000-3500": lambda rent: 2000 <= rent <= 3500,
    "over-3500": lambda rent: rent > 3500,
}


def _card(project):
    return {
        **{key: value for key, value in project.items() if key != "room_types"},
        "type_count": len(project["room_types"]),
        "cover": project["room_types"][0]["photos"][0]["url"],
    }


def list_projects(district, budget, city=None):
    in_budget = BUDGETS.get(budget)
    return [
        _card(project)
        for project in PROJECTS.values()
        if (city is None or project["city_key"] == city)
        and (district is None or project["district"] == district)
        and (in_budget is None or in_budget(project["rent_from"]))
    ]


def search_projects(intent):
    # With project-level data, only show candidates for conditions we can check.
    intent_fields = intent.model_dump(exclude_defaults=True)
    supported = {
        "district", "districts", "excluded_districts", "location_keywords",
        "max_rent", "rent", "area", "has_elevator", "sort", "unhandled",
    }
    if intent_fields.keys() - supported:
        return []
    if not (intent.included_districts or intent.location_keywords):
        return []

    def matches(project):
        district = project["district"]
        address = f'{project["city"]}市 {project["title"]} {project["address"]}'.lower()
        if intent.included_districts and district not in intent.included_districts:
            return False
        if district in intent.excluded_districts:
            return False
        if not all(word.lower() in address for word in intent.location_keywords):
            return False
        if intent.has_elevator is not None and project["has_elevator"] != intent.has_elevator:
            return False
        start_rent = project["rent_from"]
        if intent.max_rent is not None and start_rent > intent.max_rent:
            return False
        if intent.rent and not all(
            COMPARISONS[operator](start_rent, bound) for operator, bound in intent.rent.comparisons()
        ):
            return False
        return not intent.area or all(
            COMPARISONS[operator](
                Decimal(str(project["area_min" if operator.startswith(">") else "area_max"])), bound
            )
            for operator, bound in intent.area.comparisons()
        )

    projects = [project for project in PROJECTS.values() if matches(project)]
    if intent.sort:
        key = "rent_from" if intent.sort.startswith("rent") else "area_min"
        projects.sort(key=lambda project: project[key], reverse=intent.sort.endswith("_desc"))
    return [_card(project) for project in projects]
