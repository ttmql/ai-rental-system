import json
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import text

from .db import ROOT_DIR, engine
from .external_houses import PROJECTS


CATALOG_REF_PATTERN = r"^(wowqu-[0-9]{1,19}|hz-public-[a-f0-9]{24})$"
CATALOG_PUBLISHER_PHONE = "13800000000"
PUBLIC_SNAPSHOT = json.loads(
    (ROOT_DIR / "app/data/hangzhou_public_rentals.json").read_text(encoding="utf-8")
)


def public_ref(record):
    identity = [PUBLIC_SNAPSHOT["batch"], *(record[key] for key in ("district", "community", "layout", "area"))]
    return "hz-public-" + sha256(json.dumps(identity).encode()).hexdigest()[:24]


PUBLIC_RECORDS = {
    public_ref(record): {**record, "catalog_ref": public_ref(record)}
    for record in PUBLIC_SNAPSHOT["records"]
}


def describe_catalog_listing(ref):
    if ref.startswith("wowqu-"):
        project_id = ref.removeprefix("wowqu-")
        project = PROJECTS.get(project_id)
        if project:
            return {
                "title": project["title"], "district": project["district"], "catalog_ref": ref,
                "monthly_rent": project["rent_from"], "catalog_source": "官网公寓",
                "detail_url": f"/detail.html?project={project_id}",
            }
    record = PUBLIC_RECORDS.get(ref)
    if record:
        return {
            "title": f'{record["community"]} · {record["layout"]}', "district": record["district"],
            "monthly_rent": record["monthly_rent"], "catalog_source": "杭州公租房", "catalog_ref": ref,
            "detail_url": f"/detail.html?catalog={ref}",
        }
    return None


def catalog_publisher():
    with engine.connect() as connection:
        account = connection.execute(text("""
            SELECT u.user_id, COALESCE(p.nickname, u.real_name) AS real_name
            FROM sys_user u LEFT JOIN user_profile p USING (user_id)
            WHERE u.phone = :phone AND u.role_code = 'user'
        """), {"phone": CATALOG_PUBLISHER_PHONE}).mappings().one_or_none()
    return dict(account) if account else None


def published_catalog(user_id):
    publisher = catalog_publisher()
    if publisher is None or publisher["user_id"] != user_id:
        return []
    refs = [*(f"wowqu-{project_id}" for project_id in PROJECTS), *PUBLIC_RECORDS]
    return [describe_catalog_listing(ref) for ref in refs]


def with_catalog_publisher(projects):
    if not projects:
        return projects
    publisher = catalog_publisher()
    if publisher is None:
        return projects
    return [{**project, "publisher": publisher["real_name"]} for project in projects]


def require_catalog_listing(ref):
    if describe_catalog_listing(ref) is None:
        raise HTTPException(404, "没有找到这条目录房源。")


def label_catalog_rows(rows):
    for row in rows:
        item = dict(row)
        if item["catalog_ref"]:
            catalog = describe_catalog_listing(item["catalog_ref"])
            item.update(catalog or {"title": "已归档的目录房源", "catalog_source": "目录房源"})
        yield item
