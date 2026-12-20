# Blanket Run

Connects people who need winter essentials (blankets, food, clothes, medicine) with people who can give them, matched by item type and location. Built for **Winter Hacks 2026** (WeMakeDevs x AWS Builder Center).

**Live demo:** `https://gxoddzrlxqcjawfwnwr6gs2evq0upnvl.lambda-url.ap-south-1.on.aws/app` *(replace with your deployment)*

## Problem

Winter donations are scattered across WhatsApp groups and word of mouth. Someone who has 12 spare blankets has no structured way to find the shelter in their city that needs 30, and requests get buried. Blanket Run gives both sides one place to post, search by item type, and find the nearest match.

## What it does

- Post a **request** ("I need") or an **offer** ("I can give") for any item type
- Browse and filter by item type and kind
- **Find matches**: for a request, lists open offers of the same item type, same-city offers first (and the reverse for an offer)
- Track status: `open` → `matched` → `fulfilled`
- Email alert (SNS) to subscribed donors whenever a new **request** is posted
- Item type is a free-form field, so the same system covers blankets, food, clothes, medicine, and anything else

## Architecture

![Architecture](docs/architecture.png)

```
Browser ──► Lambda Function URL ──► Lambda (FastAPI + Mangum) ──► DynamoDB (table + GSI)
                                              │
                                              └──► SNS topic ──► donor email (new requests)

git push ──► GitHub Actions ──(OIDC, no stored keys)──► Lambda code update
```

The same Lambda serves both the API and the static frontend (`/app`), so the page and the API share one origin and no extra hosting is needed.

## AWS services

| Service | Use |
|---|---|
| **Lambda** (Function URL) | FastAPI backend and frontend, run through the Mangum adapter |
| **DynamoDB** | Single table with a GSI for per-item-type, newest-first queries |
| **SNS** | Emails donors when a new request is posted |
| **IAM** | Least-privilege execution role (one table, one topic); separate OIDC role for CI/CD |
| **GitHub Actions** | Builds the package and deploys on every push to `main`, using OIDC instead of long-lived AWS keys |

## Data model

Table `BlanketRun`, on-demand billing.

| Attribute | Notes |
|---|---|
| `pk` (String, partition key) | `ITEM#<uuid>` |
| `itemType` | `blanket`, `food`, `clothes`, ... (lowercased) |
| `kind` | `request` or `offer` |
| `title`, `description`, `quantity`, `location`, `contact` | Free-form details |
| `status` | `open`, `matched`, `fulfilled` |
| `createdAt` | ISO 8601 UTC timestamp |

**GSI** `type-created-index`: partition key `itemType`, sort key `createdAt`, projection ALL.

Why DynamoDB: the access patterns are "all items of one type, newest first" and "fetch one item by id". There are no joins, so a key-value store with one GSI fits, and on-demand billing means no capacity planning.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/` | Health check |
| GET | `/app` | Frontend page |
| POST | `/items` | Create a request or offer |
| GET | `/items?itemType=blanket&kind=request&status=open` | List items, newest first |
| GET | `/matches/{pk}` | Open items of the opposite kind and same type, same location first |
| PATCH | `/items/{pk}` | Advance `open` → `matched` or `matched` → `fulfilled` (for example, `{"status": "matched", "expectedStatus": "open"}`) |

## Concurrency: two people claiming the same item

Status changes use a DynamoDB **conditional write**. A transition only succeeds if the item is currently in the expected state (`open` → `matched`, `matched` → `fulfilled`). If two users click **Mark matched** at the same moment, exactly one write succeeds and the other receives `409 Conflict`; the frontend then refreshes to show the real status. The check and the write are a single atomic DynamoDB operation, so there is no read-then-write race.

## CI/CD

Every push to `main` runs `.github/workflows/deploy.yml`: it installs dependencies for the Lambda (Linux, Python 3.12) runtime, zips them with `app.py` and `index.html`, assumes an IAM role through GitHub's OIDC provider, and calls `lambda:UpdateFunctionCode`. No AWS access keys are stored in GitHub. The deploy role can only update this one function's code.

## Project structure

```
backend/
  app.py              # FastAPI app, Lambda handler (app.handler)
  requirements.txt    # fastapi, mangum, pydantic
frontend/
  index.html          # single-file UI, served by the Lambda at /app
.github/workflows/
  deploy.yml          # CI/CD
docs/
  architecture.png
```

## Setup

### 1. DynamoDB
Create table `BlanketRun`, on-demand billing:
- Partition key: `pk` (String)
- GSI `type-created-index`: partition key `itemType` (String), sort key `createdAt` (String), projection ALL

### 2. SNS
Create a Standard topic `blanket-run-alerts`, add an email subscription, and confirm it from the email. Copy the topic ARN.

### 3. Lambda
- Runtime Python 3.12, architecture x86_64, handler `app.handler`, timeout 15 s
- Environment variable: `TOPIC_ARN` = your SNS topic ARN (optional `TABLE_NAME`, default `BlanketRun`)
- Create a Function URL with auth type `NONE`. Leave Lambda's own CORS setting off, since FastAPI sets the headers.
- Execution role permissions:
  - `dynamodb:PutItem`, `GetItem`, `UpdateItem`, `Query` on the table and `<table-arn>/index/*`
  - `sns:Publish` on the topic

### 4. Build and upload (manual)
```bash
pip install -r backend/requirements.txt -t package \
  --platform manylinux2014_x86_64 --only-binary=:all: \
  --python-version 3.12 --implementation cp
cp backend/app.py frontend/index.html package/
cd package && zip -r ../function.zip .
```
Upload `function.zip` in the Lambda console. `app.py` and `index.html` must be at the top level of the zip. `boto3` is already in the Lambda runtime.

### 5. Automatic deploys (optional)
Create an IAM OIDC identity provider for `token.actions.githubusercontent.com` (audience `sts.amazonaws.com`) and a role `github-deploy` whose trust policy is limited to this repository's `main` branch and whose only permission is `lambda:UpdateFunctionCode` on the function. Set the role ARN in `deploy.yml`.

### 6. Run locally
```bash
pip install fastapi mangum pydantic boto3 uvicorn
export AWS_REGION=ap-south-1   # plus AWS credentials with access to the table
uvicorn app:app --reload --port 8080   # run from backend/
```
For a local DynamoDB (DynamoDB Local or moto), set `DDB_ENDPOINT=http://localhost:8000` and leave `TOPIC_ARN` unset to skip SNS.

## Known limitations

- **No authentication.** Anyone with the URL can post or change status. A production version would use Amazon Cognito.
- **Open CORS and a public Function URL.** Acceptable for a demo; production should sit behind API Gateway with throttling and auth.
- **Contact details are shown publicly** in listings.
- **Email-only alerts.** SNS notifies one subscribed address. Per-city and per-item-type subscriptions would use SNS message filtering.
- Matching is a simple same-type, same-city-first filter, not distance-based.
- The execution role is scoped to one table and one topic, but the Function URL itself is unauthenticated.

## Next steps

Cognito sign-in, S3 photo upload for items, per-city SNS filtering, SMS alerts, and geo-distance matching.

## Team

Arihant Golchha, solo.