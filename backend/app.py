import os, uuid
from datetime import datetime, timezone
from typing import Optional

import boto3
from boto3.dynamodb.conditions import Key
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator
from mangum import Mangum

LOCAL = os.getenv("DDB_ENDPOINT")  # set only for local DynamoDB
if LOCAL:
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "x")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "x")

REGION = os.getenv("AWS_REGION", "ap-south-1")
ddb = boto3.resource("dynamodb", region_name=REGION, endpoint_url=LOCAL)
table = ddb.Table(os.getenv("TABLE_NAME", "BlanketRun"))
sns = boto3.client("sns", region_name=REGION)
TOPIC_ARN = os.getenv("TOPIC_ARN")


def notify(item):
    if not TOPIC_ARN or item["kind"] != "request":
        return
    try:
        sns.publish(
            TopicArn=TOPIC_ARN,
            Subject=f"[Blanket Run] Someone needs: {item['title']}"[:100],
            Message=(
                f"NEW REQUEST: {item['title']} x{item['quantity']}\n"
                f"Type: {item['itemType']}\n"
                f"Location: {item['location']}\n"
                f"Details: {item['description']}"
            ),
        )
    except Exception as e:
        print("SNS publish failed:", e)  # never break posting over a notification


app = FastAPI(title="Blanket Run")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)

KINDS = {"request", "offer"}
STATUSES = {"open", "matched", "fulfilled"}


class ItemIn(BaseModel):
    itemType: str = Field(default="blanket", min_length=1, max_length=40)
    kind: str                   # request | offer
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    quantity: int = Field(default=1, ge=1)
    location: str = Field(min_length=1, max_length=120)
    contact: str = Field(min_length=1, max_length=250)

    @field_validator("itemType", "kind", "title", "location", "contact")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        return value.strip()


class StatusIN(BaseModel):
    status: str
    expectedStatus: str

@app.get("/")
def health():
    return {"ok": True}


@app.get("/app", response_class=HTMLResponse)
def ui():
    p = os.path.join(os.path.dirname(__file__), "index.html")
    with open(p, encoding="utf-8") as f:
        return f.read()


@app.post("/items")
def create_item(body: ItemIn):
    if body.kind not in KINDS:
        raise HTTPException(400, "kind must be request or offer")
    item = {
        "pk": f"ITEM#{uuid.uuid4()}",
        **body.model_dump(),
        "itemType": body.itemType.strip().lower(),
        "status": "open",
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    table.put_item(Item=item)
    notify(item)
    return item


@app.get("/items")
def list_items(
    itemType: str = "blanket",
    kind: Optional[str] = None,
    status: Optional[str] = None,
):
    res = table.query(
        IndexName="type-created-index",
        KeyConditionExpression=Key("itemType").eq(itemType.strip().lower()),
        ScanIndexForward=False,  # newest first
    )
    items = res["Items"]
    if kind:
        items = [i for i in items if i["kind"] == kind]
    if status:
        items = [i for i in items if i["status"] == status]
    return items


@app.get("/matches/{pk}")
def matches(pk: str):
    """Opposite-kind open items of the same type, same location first."""
    got = table.get_item(Key={"pk": pk}).get("Item")
    if not got:
        raise HTTPException(404, "not found")
    opposite = "offer" if got["kind"] == "request" else "request"
    res = table.query(
        IndexName="type-created-index",
        KeyConditionExpression=Key("itemType").eq(got["itemType"]),
        ScanIndexForward=False,
    )
    cands = [
        i for i in res["Items"]
        if i["kind"] == opposite and i["status"] == "open"
    ]
    cands.sort(key=lambda i: i["location"].lower() != got["location"].lower())
    return cands


@app.patch("/items/{pk}")
def update_status(pk: str, body: StatusIN):
    if body.status not in STATUSES:
        raise HTTPException(400, "bad status")
    if body.expectedStatus not in STATUSES:
        raise HTTPException(400, "bad Expected Status")
    if {"open": "matched", "matched": "fulfilled"}.get(body.expectedStatus) != body.status:
        raise HTTPException(400, "Invalid status transition")

    if body.status == "fulfilled":
        update_expression = "SET #s = :s, fulfilledAt = :t"
        value = {
            ":s": body.status,
            ":t": datetime.now(timezone.utc).isoformat(),
            ":expected": body.expectedStatus
        }

    else:
        update_expression = "SET #s = :s"
        value = {
            ":s": body.status,
            ":expected": body.expectedStatus
        }
    try:
        res = table.update_item(
            Key={"pk": pk},
            UpdateExpression=update_expression,
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues=value,
            ConditionExpression= "#s = :expected",
            ReturnValues="ALL_NEW",
        )
    except ddb.meta.client.exceptions.ConditionalCheckFailedException:
        raise HTTPException(409, "This item has already been updated by someone else.")
    
    return res["Attributes"]


handler = Mangum(app, lifespan="off")  # Lambda entry point