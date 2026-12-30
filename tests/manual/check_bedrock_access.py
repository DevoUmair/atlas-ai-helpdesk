"""Bedrock checks A, B and C.

Usage: python tests/manual/check_bedrock_access.py [region] [embed_model_id]   (defaults from .env)
"""
import json
import os
import sys

import boto3
from dotenv import load_dotenv

load_dotenv()

region = sys.argv[1] if len(sys.argv) > 1 else os.getenv("AWS_REGION")
model_id = sys.argv[2] if len(sys.argv) > 2 else os.getenv("BEDROCK_EMBED_MODEL", "amazon.titan-embed-text-v2:0")

control = boto3.client("bedrock", region_name=region)
runtime = boto3.client("bedrock-runtime", region_name=region)


def list_models():
    models = control.list_foundation_models(byOutputModality="EMBEDDING")
    return ", ".join(m["modelId"] for m in models["modelSummaries"])


def get_model():
    details = control.get_foundation_model(modelIdentifier=model_id)["modelDetails"]
    return f"{details['modelName']} ({details['modelId']})"


def invoke_model():
    response = runtime.invoke_model(
        modelId=model_id,
        body=json.dumps({"inputText": "Testing Amazon Bedrock embeddings for Atlas AI"}),
        contentType="application/json",
        accept="application/json",
    )
    data = json.loads(response["body"].read())
    return f"embedding dimension {len(data['embedding'])}"


print(f"Region: {region}\nModel:  {model_id}\n")

for name, test in (
    ("A - list embedding models", list_models),
    ("B - get model", get_model),
    ("C - invoke model", invoke_model),
):
    try:
        print(f"[PASS] {name}: {test()}")
    except Exception as error:
        print(f"[FAIL] {name}: {error}")
