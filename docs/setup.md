
## 1. Create a Python environment

Use Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install uv
python -m uv pip install -r requirements.txt
```

`uv` installs the same `requirements.txt` as pip, but resolves versions much faster.
If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process RemoteSigned` first.

## 2. Configure AWS IAM credentials

1. Sign in to the [AWS Console](https://console.aws.amazon.com/).
2. In **IAM → Users**, use a dedicated user for this demo; create an **Access key** under **Security credentials**.
3. Give the user the minimum permissions needed for `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on the project bucket and Bedrock model invocation (`bedrock:InvokeModel`) for the chosen models. Other actions may be required depending on your AWS configuration.
4. Save the access key ID and secret key securely. Do not paste them into public chats or recordings.
5. Choose `us-east-1` for the examples below (or use the actual region where your models and bucket are available).

## 3. Configure Amazon Bedrock

1. Open [Amazon Bedrock](https://console.aws.amazon.com/bedrock/).
2. Select the configured AWS region.
3. Check that your account can invoke **Amazon Nova Lite** (`amazon.nova-lite-v1:0`) and **Amazon Titan Text Embeddings V2** (`amazon.titan-embed-text-v2:0`). Model availability and access steps vary by account and region.
4. Titan V2 will generate **1024-dimensional** embeddings in this project.

## 4. Create the S3 bucket and add the required CORS

1. Open [Amazon S3](https://console.aws.amazon.com/s3/).
2. Select **Create bucket**, choose a globally unique bucket name such as `atlas-fde-documents-your-unique-suffix`, and use the configured AWS region.
3. Leave **Block all public access** enabled and enable encryption.
4. Open your bucket → **Permissions** → **Cross-origin resource sharing (CORS)** → **Edit**.
5. Paste this JSON and **Save changes**:

```json
[
  {
    "AllowedHeaders": ["*"],
    "AllowedMethods": ["POST"],
    "AllowedOrigins": [
      "http://127.0.0.1:8000",
      "http://localhost:8000"
    ],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

Uploads go from the browser straight to S3 with a presigned POST, so this rule is required. Use the exact origin shown in the address bar. In a versioned bucket, deleting a document keeps old versions.

## 5. Configure Pinecone (automatic index creation)

1. Open [Pinecone Console](https://app.pinecone.io/).
2. Create an API key and copy it.
3. **Do not manually create an index.** The project creates `atlas-enterprise-ai-index` (or your `PINECONE_INDEX_NAME`) automatically on first indexing (or when running the optional check script).
4. The index configuration is **dense vectors, dimension 1024, cosine metric, serverless AWS `us-east-1`**.
5. Your account must allow index creation and have sufficient quota.

## 6. Configure Render PostgreSQL

1. Open [Render Dashboard](https://dashboard.render.com/).
2. If needed, choose **New → Postgres**, select a database name and region, and wait for provisioning.
3. Open the database page and copy the **External Database URL** (for connections from your local PC).
4. In `.env`, set `DATABASE_URL` to that exact URL. Append `?sslmode=require` if the URL has no query string; if it already contains `?`, append `&sslmode=require` instead.
5. **Rotate the previously shared password** before reusing this database URL. If your password contains special URL characters, ensure it is properly URL-encoded.

Example structure only:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOSTNAME/DATABASE?sslmode=require
```

## 7. Configure RIUS and get the API KEY

https://www.glassflow.ai/rius

```dotenv
RIUS_API_KEY = ""
RIUS_SERVICE_NAME=atlas-ai-enterprise
RIUS_DISABLED=false
RIUS_CAPTURE_CONTENT=false

```

## 8. Get model API keys

Chat models are tried in this order, and a provider without a key is skipped:

| Order | Provider | Setting | Where to create the key |
|---|---|---|---|
| 1 | Google Gemini | `GOOGLE_API_KEY` | [Google AI Studio](https://aistudio.google.com/) |
| 2 | OpenRouter | `OPENROUTER_API_KEY` | [OpenRouter](https://openrouter.ai/) |
| 3 | Groq | `GROQ_API_KEY` | [Groq Console](https://console.groq.com/) |
| 4 | Amazon Bedrock | AWS credentials | AWS account |

One key is enough to start. NeMo Guardrails uses the same providers. Free tiers may use your prompts to improve
their products, so send demo data only.

## 9. Create the `.env` file

```powershell
Copy-Item .env.example .env
```

Copy it only the first time, because it overwrites an existing `.env`. Fill in the values. `.env.example` lists every setting with its default. The model keys are described in step 8.
Set `DEMO_PASSWORD` (12+ characters) before seeding, or leave it empty to get random passwords.

## 10. Create the database tables and demo data

```powershell
python scripts/init_db.py
python scripts/seed_demo.py
```

Both are safe to rerun.

## 11. Run the application

```powershell
uvicorn app.main:app --reload
```

- **App:** http://127.0.0.1:8000
- **API documentation:** http://127.0.0.1:8000/api/docs
- **Health:** http://127.0.0.1:8000/health/live and `/health/ready`

## 12. Run the evaluations (optional)

Upload each file in `tests/data/<department>/` with the matching audience and publish it. Then run:

```powershell
python -m tests.evals.runner.eval_runner
```

It uses your model keys and takes a few minutes. Nothing in the application is changed. Add `--mode code` to skip the
judge. The judge is `gemini-3.1-flash-lite`; set the environment variable `EVAL_JUDGE_MODEL` to use another Gemini model.
Details: [harness-and-evals.md](harness-and-evals.md).

## 13. Deployment secrets

The GitHub environment `production` needs the secrets listed in the "Validate Application Secrets" step of
`.github/workflows/cicd.yaml`, plus `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`,
`GROQ_API_KEY` and `ECR_REPOSITORY_NAME`. The EC2 runner needs the label
`atlas-ec2`. Set the variable `COOKIE_SECURE=true` once HTTPS is in front. After the first deployment, run the
seed script once against the production database to create the admin.
